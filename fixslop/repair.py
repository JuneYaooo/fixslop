"""Zero-credit repairs. Every repair records exactly which frames it touched."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field

import numpy as np

from .detect import Finding
from .media import FrameStore, VideoInfo

FRAME_METHODS = {"interpolate", "retime_bridge", "deflicker", "color_match"}
ALL_METHODS = FRAME_METHODS | {"cut", "audio_shift"}


@dataclass
class RepairResult:
    finding_id: str
    method: str
    touched: list[int] = field(default_factory=list)
    removed: list[int] = field(default_factory=list)
    note: str = ""


def _blend(a: np.ndarray, b: np.ndarray, t: float) -> np.ndarray:
    return np.clip(np.rint(a.astype(np.float32) * (1 - t) + b.astype(np.float32) * t), 0, 255).astype(np.uint8)


def motion_interpolate(store: FrameStore, left: int, right: int, count: int) -> list[np.ndarray] | None:
    """Synthesize `count` frames between left and right with FFmpeg minterpolate."""
    ids = [max(0, left - 1), left, right, min(store.count - 1, right + 1)]
    payload = b"".join(store.raw(i).tobytes() for i in ids)
    steps = count + 1
    cmd = [
        "ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p",
        "-s", f"{store.width}x{store.height}", "-r", "1", "-i", "pipe:0",
        "-vf", f"minterpolate=fps={steps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1:scd=none",
        "-f", "rawvideo", "-pix_fmt", "yuv420p", "pipe:1",
    ]
    proc = subprocess.run(cmd, input=payload, capture_output=True)
    if proc.returncode != 0:
        return None
    frames = np.frombuffer(proc.stdout, dtype=np.uint8)
    total = frames.size // store.frame_size
    if total < 2 * steps + 1:
        return None
    frames = frames[: total * store.frame_size].reshape(total, store.frame_size)
    return [frames[steps + k].copy() for k in range(1, count + 1)]


def _interpolate(store: FrameStore, f: Finding) -> RepairResult:
    a, b = f.start, f.end
    left, right = a - 1, b
    touched = list(range(a, b))
    if left < 0 or right >= store.count:
        anchor = right if left < 0 else left
        for i in touched:
            store.data[i] = store.raw(anchor)
        return RepairResult(f.id, "interpolate", touched, note="edge repair: held nearest clean frame")
    count = b - a
    synth = motion_interpolate(store, left, right, count)
    A, B = store.raw(left).copy(), store.raw(right).copy()
    used = "minterpolate"
    for k, i in enumerate(touched):
        t = (k + 1) / (count + 1)
        blend = _blend(A, B, t)
        frame = blend
        if synth is not None:
            # Reject motion-compensated output that strays from both anchors.
            limit = 1.5 * float(np.abs(A.astype(np.int16) - B.astype(np.int16)).mean()) + 2.0
            if float(np.abs(synth[k].astype(np.int16) - blend.astype(np.int16)).mean()) <= limit:
                frame = synth[k]
            else:
                used = "blend_fallback"
        else:
            used = "blend_fallback"
        store.data[i] = frame
    return RepairResult(f.id, "interpolate", touched, note=used)


def _shot_bounds(shots: list[tuple[int, int]], frame: int) -> tuple[int, int]:
    for s, e in shots:
        if s <= frame < e:
            return s, e
    return 0, 10**9


def _retime_bridge(store: FrameStore, f: Finding, shots: list[tuple[int, int]]) -> RepairResult:
    """Fill a bad span by re-spacing nearby good frames. No pixels are synthesized."""
    a, b = f.start, f.end
    s, e = _shot_bounds(shots, a)
    handle = max(b - a, 6)
    lo, hi = max(s, a - handle), min(e, store.count, b + handle)
    window = list(range(lo, hi))
    good = [i for i in window if not a <= i < b]
    if len(good) < 2:
        return _interpolate(store, f)
    snapshot = {i: store.raw(i).copy() for i in good}
    touched = []
    for pos, i in enumerate(window):
        src = good[int(round(pos * (len(good) - 1) / (len(window) - 1)))]
        if src != i:
            store.data[i] = snapshot[src]
            touched.append(i)
    return RepairResult(f.id, "retime_bridge", touched, note=f"re-spaced {len(good)} good frames over {len(window)}")


def _deflicker(store: FrameStore, f: Finding) -> RepairResult:
    """Range-limited gain correction toward the local median brightness."""
    targets = f.params.get("targets") or []
    touched = []
    for k, i in enumerate(range(f.start, f.end)):
        if k >= len(targets):
            break
        y = store.y(i).astype(np.float32)
        mean = max(float(y.mean()), 1.0)
        gain = float(np.clip(targets[k] / mean, 0.5, 2.0))
        if abs(gain - 1.0) < 1e-3:
            continue
        ny = np.clip(np.rint(y * gain), 0, 255).astype(np.uint8)
        nu = np.clip(np.rint(128 + (store.u(i).astype(np.float32) - 128) * gain), 0, 255).astype(np.uint8)
        nv = np.clip(np.rint(128 + (store.v(i).astype(np.float32) - 128) * gain), 0, 255).astype(np.uint8)
        store.data[i] = np.concatenate([ny.ravel(), nu.ravel(), nv.ravel()])
        touched.append(i)
    return RepairResult(f.id, "deflicker", touched)


def _plane_stats(frames: list[np.ndarray]) -> tuple[float, float]:
    stack = np.stack(frames).astype(np.float32)
    return float(stack.mean()), float(stack.std())


def _color_match(store: FrameStore, f: Finding) -> RepairResult:
    k = 4
    ref_ids = list(range(max(0, f.start - k), f.start))
    seg_ids = list(range(f.start, min(f.end, f.start + k)))
    if not ref_ids:
        return RepairResult(f.id, "color_match", [], note="no reference frames before the jump")
    transforms = []
    for getter in (store.y, store.u, store.v):
        rm, rs = _plane_stats([getter(i) for i in ref_ids])
        sm, ss = _plane_stats([getter(i) for i in seg_ids])
        scale = float(np.clip(rs / max(ss, 1e-3), 0.7, 1.4))
        # Leave a plane alone unless it measurably moved; noise-level fits only add error.
        if abs(scale - 1.0) < 0.03:
            scale = 1.0
        if abs(rm - sm) < 1.0 and scale == 1.0:
            rm = sm
        transforms.append((rm, sm, scale))
    touched = []
    for i in range(f.start, f.end):
        planes = []
        for getter, (rm, sm, scale) in zip((store.y, store.u, store.v), transforms):
            p = getter(i).astype(np.float32)
            planes.append(np.clip(np.rint((p - sm) * scale + rm), 0, 255).astype(np.uint8).ravel())
        store.data[i] = np.concatenate(planes)
        touched.append(i)
    return RepairResult(f.id, "color_match", touched)


def apply_frame_repair(store: FrameStore, f: Finding, method: str, shots: list[tuple[int, int]]) -> RepairResult:
    if method == "interpolate":
        return _interpolate(store, f)
    if method == "retime_bridge":
        return _retime_bridge(store, f, shots)
    if method == "deflicker":
        return _deflicker(store, f)
    if method == "color_match":
        return _color_match(store, f)
    raise ValueError(f"not a frame repair: {method}")


def shift_audio(audio: np.ndarray, offset_seconds: float, sample_rate: int) -> np.ndarray:
    """Positive offset means audio is late: move it earlier. Length is preserved."""
    samples = int(round(offset_seconds * sample_rate))
    out = np.zeros_like(audio)
    if samples > 0:
        out[: len(audio) - samples] = audio[samples:]
    elif samples < 0:
        out[-samples:] = audio[: len(audio) + samples]
    else:
        out[:] = audio
    return out


def cut_audio(audio: np.ndarray, removed: list[int], info: VideoInfo, fade_ms: float = 8.0) -> np.ndarray:
    """Remove the audio under removed frames with a tiny crossfade to avoid clicks."""
    if not removed:
        return audio
    fps = info.fps_float
    sr = int(info.sample_rate or 0)
    spans: list[list[int]] = []
    for i in sorted(removed):
        if spans and i == spans[-1][1]:
            spans[-1][1] = i + 1
        else:
            spans.append([i, i + 1])
    fade = int(sr * fade_ms / 1000)
    parts, cursor = [], 0
    for a, b in spans:
        sa, sb = int(round(a / fps * sr)), int(round(b / fps * sr))
        part = audio[cursor:sa].copy()
        if fade and len(part) >= fade:
            part[-fade:] *= np.linspace(1, 0, fade)[:, None]
        parts.append(part)
        cursor = min(sb, len(audio))
        if fade and cursor + fade <= len(audio):
            audio = audio.copy()
            audio[cursor : cursor + fade] *= np.linspace(0, 1, fade)[:, None]
    parts.append(audio[cursor:])
    return np.concatenate(parts, axis=0)
