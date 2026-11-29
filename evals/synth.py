"""Self-generated SYNTHETIC clips and defect injection. No third-party footage."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

W, H, FPS, SR = 320, 180, 24, 16000
SECONDS = 5


def _texture(rng: np.random.Generator, h: int, w: int) -> np.ndarray:
    tex = np.zeros((h, w), dtype=np.float32)
    for scale in (4, 8, 16, 32):
        grid = rng.random((h // scale + 2, w // scale + 2), dtype=np.float32)
        ys = np.linspace(0, grid.shape[0] - 1.001, h)
        xs = np.linspace(0, grid.shape[1] - 1.001, w)
        yi, xi = ys.astype(int), xs.astype(int)
        yf, xf = (ys - yi)[:, None], (xs - xi)[None, :]
        a = grid[yi][:, xi]
        b = grid[yi][:, xi + 1]
        c = grid[yi + 1][:, xi]
        d = grid[yi + 1][:, xi + 1]
        tex += ((a * (1 - xf) + b * xf) * (1 - yf) + (c * (1 - xf) + d * xf) * yf) * scale
    tex -= tex.min()
    return tex / max(float(tex.max()), 1e-6)


def _background(rng: np.random.Generator) -> np.ndarray:
    tex = _texture(rng, H * 2, W * 2)
    tint_a, tint_b = rng.uniform(25, 110, 3), rng.uniform(120, 225, 3)
    return (tint_a[None, None, :] * (1 - tex[..., None]) + tint_b[None, None, :] * tex[..., None]).astype(np.float32)


def render_shot(rng: np.random.Generator, frames: int, kind: str, start: int) -> tuple[np.ndarray, list[int]]:
    """Return RGB frames and the frame indices (clip time) of visible impact events."""
    bg = _background(rng)
    speed = {"pan": 2.2, "fast": 7.0, "slow": 0.6, "static": 0.0, "grain": 1.2, "fade": 1.5, "drift": 1.2,
             "strobe": 1.2}.get(kind, 1.5)
    angle = rng.uniform(0, 2 * np.pi)
    vx, vy = speed * np.cos(angle), speed * np.sin(angle) * 0.5
    objects = [(rng.uniform(30, W - 50), rng.uniform(25, H - 45), rng.integers(16, 34), rng.uniform(60, 240, 3),
                rng.uniform(-3.2, 3.2), rng.uniform(-2.2, 2.2)) for _ in range(3)]
    out = np.empty((frames, H, W, 3), dtype=np.uint8)
    events: list[int] = []
    # Irregular event spacing: perfectly periodic beats make any lag estimate ambiguous.
    planned, cursor = set(), int(rng.integers(3, 10))
    while cursor < frames:
        planned.add(cursor)
        cursor += int(rng.integers(9, 26))
    for t in range(frames):
        ox = int(round(W / 2 + vx * t)) % W
        oy = int(round(H / 2 + vy * t)) % H
        frame = bg[oy : oy + H, ox : ox + W].copy() if ox + W <= bg.shape[1] and oy + H <= bg.shape[0] else (
            np.roll(np.roll(bg, -oy, 0), -ox, 1)[:H, :W].copy())
        for x0, y0, size, color, dx, dy in objects:
            x = int((x0 + dx * t) % (W - size))
            y = int((y0 + dy * t) % (H - size))
            frame[y : y + size, x : x + size] = color
        # A visible impact: a small bright block appears for 2 frames, paired with a beep.
        if t in planned:
            events.append(start + t)
        if any(0 <= t - (e - start) < 2 for e in events):
            frame[8:40, 8:48] = (250, 250, 240)
        if kind == "grain":
            frame = frame + rng.normal(0, 5.0, frame.shape)
        if kind == "fade":
            frame = frame * min(1.0, min(t + 1, frames - t) / 14.0)
        if kind == "drift":
            frame = frame * (0.8 + 0.35 * t / max(frames - 1, 1))
        out[t] = np.clip(frame, 0, 255).astype(np.uint8)
    return out, events


def render_clip(seed: int, kinds: list[str]) -> tuple[np.ndarray, np.ndarray, list[int], list[int]]:
    rng = np.random.default_rng(seed)
    total = FPS * SECONDS
    cuts = sorted(int(total * (i + 1) / len(kinds)) for i in range(len(kinds) - 1))
    edges = [0, *cuts, total]
    parts, events = [], []
    for i, kind in enumerate(kinds):
        shot, ev = render_shot(rng, edges[i + 1] - edges[i], kind, edges[i])
        parts.append(shot)
        events.extend(ev)
    frames = np.concatenate(parts)
    audio = render_audio(events, total, rng)
    return frames, audio, events, cuts


def render_audio(events: list[int], total: int, rng: np.random.Generator) -> np.ndarray:
    n = int(total / FPS * SR)
    audio = rng.normal(0, 0.004, n).astype(np.float32)
    beep = int(0.07 * SR)
    env = np.exp(-np.arange(beep) / (0.018 * SR))
    for e in events:
        start = int(e / FPS * SR)
        freq = rng.uniform(500, 1400)
        tone = 0.5 * np.sin(2 * np.pi * freq * np.arange(beep) / SR) * env
        end = min(n, start + beep)
        audio[start:end] += tone[: end - start].astype(np.float32)
    return np.clip(audio, -1, 1)


def inject(frames: np.ndarray, audio: np.ndarray, defect: str, rng: np.random.Generator,
           cuts: list[int]) -> tuple[np.ndarray, np.ndarray, list[dict]]:
    frames = frames.copy()
    audio = audio.copy()
    n = len(frames)
    edges = [0, *cuts, n]
    # Pick the longest shot; keep the defect away from shot edges.
    spans = sorted(((edges[i], edges[i + 1]) for i in range(len(edges) - 1)), key=lambda s: s[1] - s[0], reverse=True)
    s, e = spans[0]
    labels: list[dict] = []
    if defect in ("glitch_noise", "glitch_shift", "glitch_black", "glitch_long"):
        length = 1 if defect != "glitch_long" else int(rng.integers(5, 9))
        if defect == "glitch_noise":
            length = int(rng.integers(1, 4))
        a = int(rng.integers(s + 12, e - 12 - length))
        for i in range(a, a + length):
            if defect in ("glitch_noise", "glitch_long"):
                frames[i] = rng.integers(0, 256, frames[i].shape, dtype=np.uint8)
            elif defect == "glitch_shift":
                frames[i] = np.roll(frames[i][:, :, ::-1], (H // 3, W // 3), (0, 1))
            else:
                frames[i] = 0
        labels.append({"defect": "glitch_frames", "start": a, "end": a + length, "variant": defect})
    elif defect == "flicker":
        length = int(rng.integers(14, min(36, e - s - 16)))
        a = int(rng.integers(s + 6, e - 6 - length))
        amp = rng.uniform(0.07, 0.16)
        for k, i in enumerate(range(a, a + length)):
            gain = 1 + amp * (1 if k % 2 else -1) * rng.uniform(0.7, 1.0)
            frames[i] = np.clip(frames[i].astype(np.float32) * gain, 0, 255).astype(np.uint8)
        labels.append({"defect": "flicker", "start": a, "end": a + length, "variant": "alternating_gain"})
    elif defect == "color_jump":
        length = int(rng.integers(12, max(13, min(40, e - s - 20))))
        a = int(rng.integers(s + 8, e - 8 - length))
        tint = np.array([rng.uniform(0.84, 0.92), rng.uniform(1.0, 1.05), rng.uniform(1.1, 1.2)], dtype=np.float32)
        if rng.random() < 0.5:
            tint = tint[::-1].copy()
        for i in range(a, a + length):
            frames[i] = np.clip(frames[i].astype(np.float32) * tint, 0, 255).astype(np.uint8)
        labels.append({"defect": "color_jump", "start": a, "end": a + length, "variant": "bounded_tint"})
    elif defect == "dropped":
        count = int(rng.integers(1, 4))
        a = int(rng.integers(s + 12, e - 12 - count))
        for i in range(a, a + count):
            frames[i] = frames[a - 1]
        labels.append({"defect": "dropped_frames", "start": a, "end": a + count, "variant": "held_previous"})
    elif defect == "audio_offset":
        ms = int(rng.choice([-320, -240, -160, 160, 240, 320]))
        samples = int(ms / 1000 * SR)
        shifted = np.zeros_like(audio)
        if samples > 0:
            shifted[samples:] = audio[:-samples]
        else:
            shifted[:samples] = audio[-samples:]
        audio = shifted
        labels.append({"defect": "audio_offset", "start": 0, "end": n, "variant": "constant", "offset_ms": ms})
    else:
        raise ValueError(defect)
    return frames, audio, labels


def encode(frames: np.ndarray, audio: np.ndarray, dest: Path, crf: int = 18) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    pcm = dest.with_suffix(".f32")
    audio.astype(np.float32).tofile(pcm)
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
           "-i", "pipe:0", "-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", str(pcm), "-c:v", "libx264", "-preset",
           "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p", "-bf", "0", "-c:a", "aac", "-b:a", "128k", str(dest)]
    subprocess.run(cmd, input=frames.tobytes(), check=True, capture_output=True)
    pcm.unlink(missing_ok=True)
