"""Generative repair (L4) through whatever video edit tool or service the user chooses.

fixslop names no service. It does the parts that must be exact and leaves the generation to the user's tool:

1. prepare (free, always): cut whole seconds around the problem (optionally a 16:9 / 9:16 crop that keeps faces out
   or gives a small problem more pixels) into `segment.mp4`, and write `job.json`: the clip, prompt, reference
   images, length, aspect, frame rate.
2. send (only with the user's own adapter): if an adapter command is configured (`--adapter` or FIXSLOP_REGEN_CMD),
   `<cmd> quote job.json` must print JSON `{"quote": "...", "note": "..."}` as its last line: what the user's own
   service would charge, in its own words; nothing is uploaded or charged. Only with `yes=True`, `<cmd> run job.json generated.mp4` does the paid call and writes the result
   (uploading, polling, resuming an interrupted task are the adapter's business). Without an adapter the user runs
   the job in their own tool.
3. import (free): conform the generated clip to the segment (source size and frame rate, exactly the segment's frame
   count; a crop is laid back over the original frames) and measure how closely it follows the original motion, so
   `mask` + `render` can put back only the repaired region and `verify` can prove everything else is untouched.
"""

from __future__ import annotations

import json
import math
import os
import shlex
import subprocess
from pathlib import Path

import numpy as np

from .media import MediaError, _run, probe
from .timeline import FFV1, _require_cfr, _fps_str, count_frames, count_packets

REGEN_SCHEMA = "fixslop.regen/v2"
ADAPTER_ENV = "FIXSLOP_REGEN_CMD"


def segment_for(start: int, end: int, n: int, fps: float, max_s: int, min_s: int = 1) -> tuple[int, int, int]:
    """Whole seconds covering start..end (edit models work in whole seconds), kept inside the video."""
    secs = max(min_s, math.ceil((end - start + 1) / fps))
    if secs > max_s:
        raise ValueError(f"{end - start + 1} frames is longer than {max_s} s; split the problem or raise --max-s")
    length = round(secs * fps)
    s0 = max(0, min(start - (length - (end - start + 1)) // 2, n - length))
    if s0 < 0 or s0 + length > n:
        raise ValueError("the video is shorter than one segment")
    return s0, s0 + length - 1, secs


def adapter_command(adapter: str | None = None) -> list[str] | None:
    cmd = adapter or os.getenv(ADAPTER_ENV, "").strip()
    if not cmd:
        return None
    if os.name != "nt":
        return shlex.split(cmd)
    # Windows: split like cmd.exe would, keeping quoted paths with spaces whole and dropping the quotes
    return [t[1:-1] if len(t) > 1 and t[0] == t[-1] == '"' else t for t in shlex.split(cmd, posix=False)]


def _adapter(cmd: list[str], action: str, *args: str, timeout: int) -> str:
    try:
        r = subprocess.run([*cmd, action, *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise MediaError(f"adapter not found: {cmd[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaError(f"adapter {action} timed out after {timeout}s; run again to resume") from exc
    if r.returncode != 0:
        raise MediaError(f"adapter {action} failed ({r.returncode}): {(r.stderr or r.stdout).strip()[-400:]}")
    return r.stdout


def quote_job(cmd: list[str], job_path: Path) -> dict:
    out = _adapter(cmd, "quote", str(job_path), timeout=120).strip()
    try:
        q = json.loads(out.splitlines()[-1])
        text = str(q["quote"]).strip()
        if not text:
            raise ValueError
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise MediaError(f'adapter quote must print JSON like {{"quote": "what your service would charge"}}; '
                         f'got {out[-200:]!r}') from exc
    return {"quote": text, "note": str(q.get("note") or "")}


def prepare(input_path: str | Path, start: int, end: int, prompt: str, out_dir: str | Path,
            images: list[str] | None = None, crop: list[float] | None = None, resolution: str = "1080p",
            max_s: int = 10, min_s: int = 1, options: dict | None = None) -> dict:
    """Cut the segment and write job.json; free and local."""
    src = Path(input_path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    info = probe(src)
    _require_cfr(info, src)
    n = count_frames(src)
    s0, s1, secs = segment_for(start, end, n, float(info.fps), max_s, min_s)
    W, H = info.width, info.height
    cx = cy = 0
    cw, ch = W, H
    if crop:
        x, y, w, h = crop
        if min(x, y) < 0 or w <= 0 or h <= 0 or x + w > 1.0001 or y + h > 1.0001:
            raise ValueError(f"crop {x},{y},{w},{h} must be fractions inside the frame (x+w and y+h at most 1)")
        cx, cy = int(x * W) // 2 * 2, int(y * H) // 2 * 2
        cw, ch = int(w * W) // 2 * 2, int(h * H) // 2 * 2
        if cw < 16 or ch < 16:
            raise ValueError(f"crop is only {cw}x{ch} pixels; make it larger")
        if abs(cw / ch - 16 / 9) > 0.03 and abs(cw / ch - 9 / 16) > 0.03:
            raise ValueError(f"crop is {cw}x{ch}; make it 16:9 or 9:16 (e.g. full width and height = width*9/16)")
    elif abs(W / H - 16 / 9) > 0.03 and abs(W / H - 9 / 16) > 0.03:
        # generators return 16:9 or 9:16; anything else would be stretched back to the source size
        raise ValueError(f"the video is {W}x{H}, not 16:9 or 9:16; pass --crop with a 16:9 or 9:16 box "
                         "around the problem (the rest of the frame stays original)")
    for p in images or []:
        if not Path(p).is_file():
            raise ValueError(f"reference image not found: {p}")
    seg = out / "segment.mp4"
    # A plain H.264 + AAC MP4 no larger than 1080p: what edit services accept most widely.
    _run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-vf",
          f"select='between(n\\,{s0}\\,{s1})',settb=1/({_fps_str(info.fps)}),setpts=N"
          + (f",crop={cw}:{ch}:{cx}:{cy}" if crop else "")
          + ",scale='if(gt(iw,ih),min(1920,iw),-2)':'if(gt(iw,ih),-2,min(1920,ih))':flags=lanczos",
          "-r", _fps_str(info.fps), "-fps_mode", "cfr", "-map", "0:v:0", "-map", "1:a", "-shortest",
          "-c:v", "libx264", "-crf", "14", "-preset", "medium", "-profile:v", "high", "-pix_fmt", "yuv420p",
          "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", "-t", str(secs), str(seg)])
    job = {"schema": REGEN_SCHEMA, "input": str(src.resolve()), "problem": [start, end], "segment": [s0, s1],
           "frames": s1 - s0 + 1, "seconds": secs, "fps": _fps_str(info.fps),
           "crop_px": [cx, cy, cw, ch] if crop else None, "aspect_ratio": "9:16" if ch > cw else "16:9",
           "resolution": resolution, "prompt": prompt,
           "reference_video": str(seg.resolve()),
           "reference_images": [str(Path(p).resolve()) for p in images or []],
           "options": options or {}}
    (out / "job.json").write_text(json.dumps(job, indent=2, ensure_ascii=False), encoding="utf-8")
    return job


def _alignment(a: Path, b: Path, frames: int, w: int = 96) -> dict:
    """How closely the edit follows the original's motion: mean grey difference per frame, and
    the frame offset (-3..3) that matches best. Large differences everywhere mean the model
    re-staged the shot and only a tight mask can use it."""
    def grey(p: Path) -> np.ndarray:
        raw = _run(["ffmpeg", "-v", "error", "-i", str(p), "-vf", f"scale={w}:-2,format=gray", "-frames:v", str(frames),
                    "-f", "rawvideo", "-"]).stdout
        arr = np.frombuffer(raw, np.uint8).astype(np.float32)
        return arr.reshape(frames, -1)
    x, y = grey(a), grey(b)
    per = np.abs(x - y).mean(axis=1)
    best = min(range(-3, 4), key=lambda k: float(np.abs(x[max(0, k):frames + min(0, k)] -
                                                       y[max(0, -k):frames + min(0, -k)]).mean()))
    return {"mean_diff": round(float(per.mean()), 2), "max_diff": round(float(per.max()), 2), "best_offset": best}


def conform(out_dir: str | Path, generated: str | Path) -> dict:
    """Fit a generated clip to the job's segment: source size and frame rate, exactly its frame count."""
    out = Path(out_dir)
    job = json.loads((out / "job.json").read_text(encoding="utf-8"))
    src, raw = Path(job["input"]), Path(generated)
    if not raw.is_file():
        raise ValueError(f"generated clip not found: {raw}")
    info = probe(src)
    s0, s1 = job["segment"]
    frames = s1 - s0 + 1
    fr = _fps_str(info.fps)
    crop = job.get("crop_px")
    cx, cy, cw, ch = crop if crop else (0, 0, info.width, info.height)
    conformed = out / "regen.mkv"
    fit = f"scale={cw}:{ch}:flags=lanczos,fps={fr},tpad=stop_mode=clone:stop=30"
    seg_full = out / "segment_full.mkv"
    _run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vf",
          f"select='between(n\\,{s0}\\,{s1})',settb=1/({fr}),setpts=N", "-frames:v", str(frames), *FFV1,
          str(seg_full)])
    if crop:  # lay the repaired part back over the original frames
        _run(["ffmpeg", "-v", "error", "-y", "-i", str(seg_full), "-i", str(raw), "-filter_complex",
              f"[1:v]{fit},settb=1/({fr}),setpts=N[fg];[0:v][fg]overlay={cx}:{cy}:eof_action=repeat,format=yuv420p[v]",
              "-map", "[v]", "-frames:v", str(frames), "-an", *FFV1, str(conformed)])
    else:
        _run(["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-vf", fit,
              "-frames:v", str(frames), "-an", "-pix_fmt", "yuv420p", *FFV1, str(conformed)])
    got = count_packets(conformed)
    if got != frames:
        raise MediaError(f"conformed clip has {got} frames, wanted {frames}")
    report = {**job, "generated": str(raw.resolve()), "file": str(conformed.resolve()),
              "use": {"file": str(conformed.resolve()), "frames": frames, "covers": [s0, s1]},
              "alignment": _alignment(seg_full, conformed, frames)}
    (out / "regen.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def regen(input_path: str | Path, start: int, end: int, prompt: str, out_dir: str | Path,
          images: list[str] | None = None, crop: list[float] | None = None, resolution: str = "1080p",
          max_s: int = 10, min_s: int = 1, options: dict | None = None, adapter: str | None = None,
          yes: bool = False, run_timeout: int = 3600) -> dict:
    """Prepare the job; quote it with the user's adapter if there is one; run and conform only with yes=True."""
    out = Path(out_dir)
    job = prepare(input_path, start, end, prompt, out, images, crop, resolution, max_s, min_s, options)
    cmd = adapter_command(adapter)
    report = {**job, "adapter": bool(cmd)}
    if cmd:
        q = quote_job(cmd, out / "job.json")
        report["quote"] = q
    if not (yes and cmd):
        report["dry_run"] = True
        (out / "regen.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        return report
    generated = out / "generated.mp4"
    _adapter(cmd, "run", str(out / "job.json"), str(generated), timeout=run_timeout)
    return {**conform(out, generated), "adapter": True, "quote": report["quote"]}

