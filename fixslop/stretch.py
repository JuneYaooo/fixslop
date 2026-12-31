"""STRETCH helper: turn source frames A..B into exactly M frames for a `file` segment.

Uses RIFE (rife-ncnn-vulkan, MIT, installed by the user) when available, else ffmpeg
minterpolate; `repeat` duplicates frames (no ghosting, visible stutter). On three real AI clips
RIFE was 0.9-3.2 dB closer to the true in-between frames than minterpolate."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .media import MediaError, _run, probe
from .timeline import FFV1, _require_cfr, count_packets


def find_rife() -> Path | None:
    env = os.environ.get("FIXSLOP_RIFE")
    if env and Path(env).exists():
        return Path(env)
    exe = shutil.which("rife-ncnn-vulkan")
    return Path(exe) if exe else None


def stretch(input_path: str | Path, start: int, end: int, frames: int, out: str | Path,
            method: str = "auto", model: str = "rife-v4.6", bridge: bool = False) -> dict:
    """bridge: use only frames A and B and morph from one to the other (drops what is between them),
    for a seam between two clips or to replace a bad stretch with motion from A to B."""
    src = Path(input_path)
    out = Path(out)
    info = probe(src)
    _require_cfr(info, src)
    fps = info.fps
    n = 2 if bridge else end - start + 1
    if start < 0 or end < start or frames < 1:
        raise ValueError("need 0 <= start <= end and frames >= 1")
    rife = find_rife()
    if method == "auto":
        method = "rife" if rife else "blend"
    if method == "rife" and not rife:
        raise MediaError("RIFE not found: install rife-ncnn-vulkan (MIT) and put it on PATH or set FIXSLOP_RIFE; "
                         "or use --method blend")
    out.parent.mkdir(parents=True, exist_ok=True)
    pick = f"eq(n\\,{start})+eq(n\\,{end})" if bridge else f"between(n\\,{start}\\,{end})"
    sel = f"select='{pick}',settb=1/({fps}),setpts=N"
    # Endpoints must land on A and B, or the join with the next segment jumps: scale the
    # N-1 intervals to M-1 intervals, not N frames to M frames.
    k = (frames - 1) / (n - 1) if n > 1 else float(frames)
    dropped = 0
    if method == "rife":
        with tempfile.TemporaryDirectory(prefix="fixslop-rife-") as tmp:
            t = Path(tmp)
            (t / "in").mkdir()
            (t / "out").mkdir()
            _run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-map", "0:v:0", "-vf", sel,
                  "-fps_mode", "passthrough", "-start_number", "0", str(t / "in" / "%06d.png")])
            inputs = sorted((t / "in").glob("[!.]*.png"))
            if len(inputs) != n:
                raise MediaError(f"could not read frames {start}-{end}")
            # Footage converted from 24 to 30 fps repeats every 5th frame; interpolating those
            # repeats makes the slow motion stall. Drop exact repeats (never A or B) first.
            dropped = 0
            if n > 2:
                from PIL import Image
                import numpy as np
                small = [np.asarray(Image.open(f).convert("L").resize((64, 64)), np.float32) for f in inputs]
                for i in range(1, n - 1):
                    if np.abs(small[i] - small[i - 1]).mean() < 0.3:
                        inputs[i].unlink()
                        dropped += 1
                for i, f in enumerate(sorted((t / "in").glob("[!.]*.png"))):
                    f.rename(t / "in" / f"r{i:06d}.png")
                n -= dropped
            models = rife.parent / model
            # rife-ncnn-vulkan puts output frame j at source time j*N/M', so asking for M frames
            # reaches B early and repeats it. Ask for M' = N*q frames (a grid of 1/q frame with B
            # exactly on it), then keep the M frames nearest the wanted times i*(N-1)/(M-1).
            q = max(1, -(-(frames - 1) // max(1, n - 1)))
            total = n * q
            proc = subprocess.run([str(rife), "-i", str(t / "in"), "-o", str(t / "out"), "-n", str(total),
                                   "-m", str(models if models.exists() else model), "-f", "%08d.png"],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=rife.parent)
            got = sorted((t / "out").glob("[!.]*.png"))
            if proc.returncode != 0 or len(got) != total:
                raise MediaError(f"RIFE produced {len(got)} of {total} frames: {proc.stderr.strip()[-300:]}")
            (t / "keep").mkdir()
            for i in range(frames):
                j = round(i * (n - 1) / (frames - 1) * q) if frames > 1 else 0
                shutil.copy(got[min(j, total - 1)], t / "keep" / f"{i + 1:08d}.png")
            _run(["ffmpeg", "-v", "error", "-y", "-framerate", str(fps), "-start_number", "1",
                  "-i", str(t / "keep" / "%08d.png"), "-pix_fmt", info.pix_fmt or "yuv420p", *FFV1, str(out)])
    elif method in ("blend", "repeat"):
        interp = f"minterpolate=fps={fps}:mi_mode=mci" if method == "blend" else f"fps={fps}"
        _run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-map", "0:v:0", "-vf",
              # pad one copy of B first: minterpolate needs a frame after B to emit B itself
              f"{sel},tpad=stop_mode=clone:stop=2,setpts=PTS*{k},{interp},tpad=stop_mode=clone:stop={max(4, int(k) + 2)}",
              "-frames:v", str(frames), "-an", "-pix_fmt", info.pix_fmt or "yuv420p", *FFV1, str(out)])
    else:
        raise ValueError("method must be auto, rife, blend or repeat")
    got = count_packets(out)
    if got != frames:
        raise MediaError(f"stretch wrote {got} frames, wanted {frames}")
    return {"output": str(out), "method": method, "source": [start, end], "frames": frames, "factor": round(k, 3),
            "bridge": bridge, "repeated_frames_dropped": dropped if method == "rife" else 0}
