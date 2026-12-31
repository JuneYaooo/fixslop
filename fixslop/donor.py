"""Find a stable clone source for small defects on a locally consistent surface."""

from __future__ import annotations

import itertools
import math
from copy import deepcopy

import numpy as np

from .media import MediaError
from .timeline import _raw_frames

# Conservative heuristics for low-contrast surfaces in 8-bit YUV, not a quality verdict.
MAX_DONOR_COST = 32
MAX_SAMPLE_FRAMES = 8
MAX_CHOICES = 3


def _planes(raw, w, h):
    n = w * h
    return (raw[:n].reshape(h, w), *raw[n:].reshape(2, h // 2, w // 2))


def _pose(keys, frame):
    for a, b in itertools.pairwise(keys):
        if frame <= b[0]:
            u = (frame - a[0]) / (b[0] - a[0])
            return np.array(a[1:]) * (1 - u) + np.array(b[1:]) * u
    return np.array(keys[-1][1:], float)


def _extent(pose):
    x, y, w, h, angle = pose
    r = math.radians(angle)
    c, s = math.cos(r), math.sin(r)
    return x, y, math.hypot(w * c, h * s) / 2, math.hypot(w * s, h * c) / 2


def _colors(planes, x, y):
    return np.stack((planes[0][y, x], planes[1][y // 2, x // 2], planes[2][y // 2, x // 2]), axis=-1).astype(
        np.float32
    )


def _context(planes, pose, ceiling):
    """Sample just outside the ellipse. Prefer the dominant surface over outliers on a crossing edge."""
    x, y, w, h, angle = pose
    r = math.radians(angle)
    a = np.arange(64) * (math.tau / 64)
    u, v = (w / 2 + 2) * np.cos(a), (h / 2 + 2) * np.sin(a)
    xx = np.floor(x + u * math.cos(r) - v * math.sin(r)).astype(int)
    yy = np.floor(y + v * math.cos(r) + u * math.sin(r)).astype(int)
    height, width = planes[0].shape
    valid = (xx >= 0) & (xx < width) & (yy >= 0) & (yy < height)
    colors = _colors(planes, xx[valid], yy[valid])
    return colors[colors[:, 0] < ceiling]


def _locations(pose, blocked, width, height):
    x, y, bw, bh, _ = pose
    # Try a full patch first, but also allow a narrow strip of clean texture.
    for scale in (1.0, 0.7, 0.45):
        w, h = max(2, round(bw * scale)), max(2, round(bh * scale))
        dx, dy = np.meshgrid(np.arange(-10, 11) * bw / 5, np.arange(-10, 11) * bh / 5)
        xx, yy = np.rint(x + dx.ravel()).astype(int), np.rint(y + dy.ravel()).astype(int)
        ok = (xx - w / 2 >= 2) & (xx + w / 2 <= width - 2) & (yy - h / 2 >= 2) & (yy + h / 2 <= height - 2)
        for cx, cy, rx, ry in blocked:
            ok &= (abs(xx - cx) > rx + w / 2 + 2) | (abs(yy - cy) > ry + h / 2 + 2)
        if ok.any():
            yield xx[ok], yy[ok], w, h, scale


def _options(planes, frame, pose, blocked, ceiling):
    height, width = planes[0].shape
    # Fixed sample budget per candidate, independent of input resolution.
    gy, gx = np.mgrid[-0.5:0.5:13j, -0.5:0.5:13j]
    inside = gx * gx + gy * gy <= 0.25
    for x, y, w, h, scale in _locations(pose, blocked, width, height):
        xx = np.floor(x[:, None] + gx[inside] * w).astype(int)
        yy = np.floor(y[:, None] + gy[inside] * h).astype(int)
        colors = _colors(planes, xx, yy)
        center = np.median(colors, axis=1)
        diff = np.linalg.norm(colors - center[:, None, :], axis=2)
        # Penalize a thin line, lettering or a second object even on a mostly flat patch.
        spread = diff.mean(axis=1)
        noise = spread + 0.3 * diff.max(axis=1)
        distance = np.hypot((x - pose[0]) / pose[2], (y - pose[1]) / pose[3])
        for k in np.flatnonzero(colors[:, :, 0].max(axis=1) < ceiling):
            box = [frame, int(x[k]), int(y[k]), w, h, 0]
            yield box, center[k], float(noise[k]), float(distance[k] + (1 - scale) * 4)


def _rank(context, candidates):
    if not candidates or not context:
        raise ValueError("no usable donor or surrounding pixels; supply a manual donor")
    # Evaluate every donor against all sampled frames, not just the frame it came from.
    colors = np.concatenate(context)
    if len(colors) < 8:
        raise ValueError("insufficient visible context for donor search")
    dist = np.linalg.norm(colors[:, None, :] - colors[None, :, :], axis=2)
    density = (1 / (1 + (dist / 10) ** 2)).mean(axis=1)
    support = dist[density.argmax()] <= 16
    if support.mean() < 0.25:
        raise ValueError("no consistent surrounding texture; supply a manual donor")
    target = np.median(colors[support], axis=0)
    ranked = []
    for box, center, noise, penalty in candidates:
        mismatch = float(np.linalg.norm(center - target))
        cost = mismatch + noise + penalty
        ranked.append(
            {
                "donor": box,
                "cost": round(cost, 3),
                "color_error": round(mismatch, 3),
                "texture_penalty": round(noise, 3),
            }
        )
    ranked.sort(key=lambda r: r["cost"])
    best = ranked[0]
    if best["cost"] > MAX_DONOR_COST:
        raise ValueError("poor donor match; supply a manual donor")
    choices = []
    for row in ranked:
        if row["cost"] > MAX_DONOR_COST or len(choices) == MAX_CHOICES:
            break
        f, x, y, w, h, _ = row["donor"]
        if any(
            i == f and abs(x - a) < (bw + w) / 2 and abs(y - b) < (bh + h) / 2
            for i, a, b, bw, bh, _ in (item["donor"] for item in choices)
        ):
            continue
        choices.append(row)
    return {"surround_yuv": target.tolist(), "support": round(float(support.mean()), 3), "choices": choices}


def exclusions(plan):
    return [(x + w / 2, y + h / 2, w / 2, h / 2) for x, y, w, h in plan.get("exclude", [])]


def resolve(video, plan, w, h):
    """Sample explicit keys only. The limit bounds memory even for long tracked clips."""

    resolved = deepcopy(plan)
    tracks = resolved["tracks"]
    samples = {}
    for j, t in enumerate(tracks):
        if t.get("auto"):
            keys = t["keys"]
            for k in np.linspace(0, len(keys) - 1, min(MAX_SAMPLE_FRAMES, len(keys)), dtype=int):
                samples.setdefault(keys[k][0], []).append(j)
    if not samples:
        return resolved, []
    contexts = [[] for _ in tracks]
    options = [[] for _ in tracks]
    start, end = min(samples), max(samples)
    for frame, raw in enumerate(_raw_frames(video, start, end - start + 1, w, h, "yuv420p"), start):
        if frame not in samples:
            continue
        planes = _planes(raw, w, h)
        blocked = exclusions(plan) + [
            _extent(_pose(t["keys"], frame)) for t in tracks if t["keys"][0][0] <= frame <= t["keys"][-1][0]
        ]
        for j in samples.pop(frame):
            t = tracks[j]
            pose = _pose(t["keys"], frame)
            ceiling = t.get("protect_above", 256)
            contexts[j].append(_context(planes, pose, ceiling))
            options[j].extend(_options(planes, frame, pose, blocked, ceiling))
    if samples:
        raise MediaError("incomplete decode during donor search")
    report = []
    for j, t in enumerate(tracks):
        if t.pop("auto", False):
            try:
                row = _rank(contexts[j], options[j])
            except ValueError as exc:
                raise ValueError(f"track {j}: {exc}") from exc
            t["donor"] = row["choices"][0]["donor"]
            report.append({"track": j, **row})
    return resolved, report
