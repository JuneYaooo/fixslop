"""FFmpeg-backed decode/encode. Frames are streamed; only those being repaired are kept, as raw yuv420p."""

from __future__ import annotations

import bisect
import functools
import hashlib
import json
import math
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np


class MediaError(RuntimeError):
    pass


def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, capture_output=True, **kw)
    if proc.returncode != 0:
        tail = proc.stderr.decode("utf-8", "replace")[-600:]
        raise MediaError(f"{cmd[0]} failed: {tail}")
    return proc


@dataclass(frozen=True)
class VideoInfo:
    width: int
    height: int
    fps: Fraction
    pix_fmt: str
    has_audio: bool
    audio_codec: str | None
    sample_rate: int | None
    channels: int | None
    duration: float
    variable_frame_rate: bool = False
    # Only stored for irregular streams. Includes the end of the final frame.
    frame_times: tuple[float, ...] = ()
    reported_fps: Fraction | None = None

    @property
    def fps_float(self) -> float:
        return float(self.fps)

    def seconds_at(self, frame: int) -> float:
        if self.frame_times:
            if not 0 <= frame < len(self.frame_times):
                raise MediaError(f"frame {frame} is outside the presentation timeline")
            return round(self.frame_times[frame], 3)
        return round(float(frame / self.fps), 3)

    def frame_at(self, seconds: float, *, nearest: bool = False) -> int:
        """Frame on screen at a given time, or the nearest onset for beat markers."""
        t = max(0.0, seconds)
        if not self.frame_times:
            return round(t * self.fps) if nearest else int(t * self.fps)
        last = len(self.frame_times) - 2
        i = min(last, bisect.bisect_right(self.frame_times, t) - 1)
        if nearest and i < last and self.frame_times[i + 1] - t < t - self.frame_times[i]:
            i += 1
        return i

    def last_before(self, seconds: float) -> int:
        """Last visible frame of a half-open interval ending at seconds."""
        if not self.frame_times:
            return max(0, math.ceil(seconds * self.fps) - 1)
        return max(0, min(len(self.frame_times) - 2, bisect.bisect_left(self.frame_times, seconds) - 1))


@functools.lru_cache(maxsize=16)
def _irregular_clock(path: str, size: int, mtime_ns: int, tick: Fraction, fps: Fraction) -> tuple[Fraction, tuple]:
    """Check actual timestamps even when both ffprobe rates agree. Use packet PTS as a cheap
    screen. Only decode a suspect stream, since edit lists and reordered packets can mislead.
    The file version in the cache key keeps repeated probe calls from reading the film again."""
    def regular(pts: list[int]) -> bool:
        period = 1 / (tick * fps)
        # Relative timestamps incorporate rounding of both the first and current tick.
        return all((i == 0 or t > pts[i - 1]) and
                   abs((t - pts[0]) * period.denominator - i * period.numerator) <= period.denominator
                   for i, t in enumerate(pts))

    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries"]
    raw = _run([*cmd, "packet=pts,flags", "-of", "csv=p=0", path]).stdout
    packets = []
    for line in raw.splitlines():
        fields = line.split(b",", 2)
        if len(fields) >= 2 and b"D" not in fields[1]:
            try:
                packets.append(int(fields[0]))
            except ValueError:
                break
    else:
        if packets and regular(sorted(packets)):
            return fps, ()
    frames = json.loads(_run([*cmd, "frame=best_effort_timestamp,duration", "-of", "json", path]).stdout)["frames"]
    if len(frames) < 2:
        return fps, ()
    if any("best_effort_timestamp" not in row for row in frames):
        raise MediaError("missing presentation timestamps on an irregular stream")
    pts = [int(row["best_effort_timestamp"]) for row in frames]
    if regular(pts):
        return fps, ()
    if any(a >= b for a, b in zip(pts, pts[1:])):
        raise MediaError("non-increasing presentation timestamps, check the source timeline")
    measured = (len(pts) - 1) / ((pts[-1] - pts[0]) * tick)
    times = [float((t - pts[0]) * tick) for t in pts]
    tail = int(frames[-1].get("duration") or 0)
    times.append(times[-1] + float(tail * tick if tail > 0 else 1 / measured))
    return measured, tuple(times)


def probe(path: str | Path) -> VideoInfo:
    out = _run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]).stdout
    data = json.loads(out)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    if video is None:
        raise MediaError(f"no video stream in {path}")
    rate = video.get("avg_frame_rate") or "0/1"
    if rate in ("0/0", "0/1"):
        rate = video.get("r_frame_rate", "0/1")
    try:
        fps = Fraction(rate)
    except (ValueError, ZeroDivisionError) as exc:
        raise MediaError("could not determine frame rate") from exc
    if fps <= 0:
        raise MediaError("could not determine frame rate")
    try:
        nominal = Fraction(video.get("r_frame_rate", "0/1"))
    except (ValueError, ZeroDivisionError):
        nominal = fps
    vfr = nominal > 0 and abs(float(nominal) - float(fps)) / float(fps) > 0.005
    reported_fps = fps
    src = Path(path).resolve()
    stat = src.stat()
    fps, times = _irregular_clock(str(src), stat.st_size, stat.st_mtime_ns, Fraction(video["time_base"]), fps)
    return VideoInfo(
        width=int(video["width"]),
        height=int(video["height"]),
        fps=fps,
        pix_fmt=video.get("pix_fmt", "unknown"),
        has_audio=audio is not None,
        audio_codec=audio.get("codec_name") if audio else None,
        sample_rate=int(audio["sample_rate"]) if audio else None,
        channels=int(audio.get("channels", 1)) if audio else None,
        duration=float(data.get("format", {}).get("duration", 0.0)),
        variable_frame_rate=vfr or bool(times),
        frame_times=times,
        reported_fps=reported_fps,
    )


def split_planes(frame: np.ndarray, width: int, height: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Y, U and V views of one raw yuv420p frame."""
    cw, ch = (width + 1) // 2, (height + 1) // 2
    y_size, c_size = width * height, cw * ch
    return (frame[:y_size].reshape(height, width), frame[y_size : y_size + c_size].reshape(ch, cw),
            frame[y_size + c_size :].reshape(ch, cw))


class FrameStore:
    """The few raw frames a repair works on, by their number in the film, in one small file.
    A whole film is never stored: uncompressed 1080p is 3 MB a frame, tens of GB for a few minutes."""

    def __init__(self, path: Path, width: int, height: int, count: int, ids: Iterable[int]):
        self.width, self.height, self.count = width, height, count
        self.frame_size = width * height + 2 * ((width + 1) // 2) * ((height + 1) // 2)
        self.slots = {i: slot for slot, i in enumerate(sorted(set(ids)))}
        need, free = len(self.slots) * self.frame_size, shutil.disk_usage(Path(path).parent).free
        if need > free:
            raise MediaError(f"not enough disk space for the frames to repair: {need / 1e9:.1f} GB needed in "
                             f"{Path(path).parent}, {free / 1e9:.1f} GB free")
        self.data = np.memmap(path, dtype=np.uint8, mode="w+", shape=(max(1, len(self.slots)), self.frame_size))

    def __contains__(self, i: int) -> bool:
        return i in self.slots

    def raw(self, i: int) -> np.ndarray:
        return self.data[self.slots[i]]

    def put(self, i: int, frame: np.ndarray) -> None:
        self.data[self.slots[i]] = frame

    def planes(self, i: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        return split_planes(self.raw(i), self.width, self.height)

    def y(self, i: int) -> np.ndarray:
        return self.planes(i)[0]

    def u(self, i: int) -> np.ndarray:
        return self.planes(i)[1]

    def v(self, i: int) -> np.ndarray:
        return self.planes(i)[2]

    def rgb(self, i: int) -> np.ndarray:
        y, u, v = (plane.astype(np.float32) for plane in self.planes(i))
        u = np.repeat(np.repeat(u, 2, 0), 2, 1)[: self.height, : self.width] - 128
        v = np.repeat(np.repeat(v, 2, 0), 2, 1)[: self.height, : self.width] - 128
        y = (y - 16) * 1.164
        rgb = np.stack([y + 1.596 * v, y - 0.392 * u - 0.813 * v, y + 2.017 * u], axis=-1)
        return np.clip(rgb, 0, 255).astype(np.uint8)

    def close(self) -> None:
        """Release the memory map, so the temp directory holding it can be deleted on Windows."""
        mm = getattr(self.data, "_mmap", None)
        self.data = None
        if mm is not None:
            try:
                mm.close()
            except BufferError:  # a view is still alive; the temp directory cleanup tolerates it
                pass


def analysis_size(info: VideoInfo, max_height: int | None = None) -> tuple[int, int]:
    if max_height and info.height > max_height:
        return int(round(info.width * max_height / info.height / 2)) * 2, max_height
    return info.width, info.height


def stream_frames(path: str | Path, size: tuple[int, int], source: VideoInfo) -> Iterator[np.ndarray]:
    """Every frame in order as raw yuv420p, straight from the decoder and never written to disk.
    A size other than the source's scales the picture; frame numbers are unchanged."""
    w, h = size
    frame_size = w * h + 2 * ((w + 1) // 2) * ((h + 1) // 2)
    scale = [] if size == (source.width, source.height) else ["-vf", f"scale={w}:{h}"]
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:v:0", *scale, "-fps_mode", "passthrough",
           "-f", "rawvideo", "-pix_fmt", "yuv420p", "pipe:1"]
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err)
        try:
            count = 0
            while True:
                frame = np.empty(frame_size, dtype=np.uint8)
                got = proc.stdout.readinto(frame)
                if got < frame_size:
                    break
                count += 1
                yield frame
            if proc.wait() != 0:
                err.seek(0)
                raise MediaError(f"ffmpeg failed: {err.read().decode('utf-8', 'replace')[-600:]}")
            if got:
                raise MediaError(f"decoder stopped inside frame {count}")
            if not count:
                raise MediaError("decoded zero frames")
        finally:
            proc.stdout.close()
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def read_audio(path: str | Path, sample_rate: int, channels: int) -> np.ndarray:
    """Decode audio as float32 shaped (samples, channels)."""
    out = _run([
        "ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "f32le", "-acodec", "pcm_f32le",
        "-ar", str(sample_rate), "-ac", str(channels), "-",
    ]).stdout
    return np.frombuffer(out, dtype=np.float32).reshape(-1, channels).copy()


def write_outputs(
    frames: Iterable[np.ndarray],
    info: VideoInfo,
    master: Path,
    delivery: Path,
    source: Path,
    audio: np.ndarray | None,
    crf: int = 16,
) -> None:
    """Write a lossless FFV1 master and an H.264 delivery file.

    `audio=None` means the source audio stream is untouched and is stream-copied.
    """
    size = f"{info.width}x{info.height}"
    rate = f"{info.fps.numerator}/{info.fps.denominator}"
    pcm_path = master.with_suffix(".pcm")
    inputs = ["-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", size, "-r", rate, "-i", "pipe:0"]
    audio_in: list[str] = []
    if info.has_audio:
        if audio is None:
            audio_in = ["-i", str(source)]
        else:
            audio.astype(np.float32).tofile(pcm_path)
            audio_in = ["-f", "f32le", "-ar", str(info.sample_rate), "-ac", str(info.channels), "-i", str(pcm_path)]
    maps = ["-map", "0:v:0"] + (["-map", "1:a:0"] if info.has_audio else [])
    if info.has_audio and audio is None:
        master_a = ["-c:a", "copy"]
        delivery_a = ["-c:a", "copy"] if info.audio_codec == "aac" else ["-c:a", "aac", "-b:a", "192k"]
    else:
        master_a = ["-c:a", "pcm_s16le"] if info.has_audio else []
        delivery_a = ["-c:a", "aac", "-b:a", "192k"] if info.has_audio else []
    cmd = [
        "ffmpeg", "-v", "error", "-y", *inputs, *audio_in, *maps,
        "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv420p", *master_a, str(master),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for frame in frames:
            proc.stdin.write(frame)
        proc.stdin.close()
    except BrokenPipeError:
        pass
    except BaseException:
        proc.kill()
        proc.wait()
        master.unlink(missing_ok=True)  # it would look like a finished, shorter film
        raise
    err = proc.stderr.read()
    if proc.wait() != 0:
        master.unlink(missing_ok=True)
        raise MediaError(f"ffmpeg master encode failed: {err.decode('utf-8', 'replace')[-500:]}")
    _run([
        "ffmpeg", "-v", "error", "-y", "-i", str(master), "-map", "0:v:0",
        *(["-map", "0:a:0"] if info.has_audio else []),
        "-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        *(["-c:a", "aac", "-b:a", "192k"] if info.has_audio and delivery_a[1] != "copy" else delivery_a),
        str(delivery),
    ])
    pcm_path.unlink(missing_ok=True)


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def cfr_hint(path, info) -> str:
    """How to make a variable-frame-rate file constant; frame numbers change, so rescan after."""
    standard = {"24000/1001": 23.976, "24": 24, "25": 25, "30000/1001": 29.97, "30": 30, "50": 50,
                "60000/1001": 59.94, "60": 60}
    rate = min(standard, key=lambda k: abs(standard[k] - float(info.fps)))
    return (f"convert to constant frame rate first: ffmpeg -n -i {shlex.quote(str(path))} -map 0:v:0 -map '0:a?' "
            f"-fps_mode cfr -r {rate} -c:v ffv1 -c:a copy cfr.mkv, then scan cfr.mkv again (frame numbers may change)")

