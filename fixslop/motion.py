"""Local, model-free correspondence estimates for sparse repair plans."""

from __future__ import annotations

import itertools

import numpy as np


def improves(before, after):
    """Require more than one paired standard error of improvement over the simpler path."""
    gap = np.subtract(before, after)
    return gap.mean() > gap.std() / np.sqrt(len(gap))


def _offsets(radius, step):
    axis = np.arange(-radius, radius + 1) * step
    return np.stack(np.meshgrid(axis, axis), axis=-1).reshape(-1, 2)


def _sample(im, centers, offsets):
    """Scalar luma samples for a batch of point windows."""
    p = np.rint(centers).astype(int)[..., None, :] + offsets
    h, w = im.shape
    return im[p[..., 1].clip(0, h - 1), p[..., 0].clip(0, w - 1)].astype(np.float32)


def _cost(a, b):
    # Symmetric normalized squared difference, retaining some sensitivity to brightness.
    diff = a - b
    return (np.mean(diff**2, axis=-1) - 0.8 * np.mean(diff, axis=-1) ** 2) / (a.var(axis=-1) + b.var(axis=-1) + 8)


def _features(im, grid, pad):
    """One well localized point per textured cell. Mix corners and garment-like ridges."""
    h, w = im.shape
    lower = np.maximum(np.floor(grid.min((0, 1)) - pad), 2).astype(int)
    upper = np.minimum(np.ceil(grid.max((0, 1)) + pad), [w - 2, h - 2]).astype(int)
    nx, ny = np.clip((upper - lower) // 22, 3, 9)
    area = im[lower[1] - 2 : upper[1] + 2, lower[0] - 2 : upper[0] + 2].astype(np.float32)
    if min(area.shape) < 9:
        raise ValueError("grid lacks texture support")
    gx = area[1:-1, 2:] - area[1:-1, :-2]
    gy = area[2:, 1:-1] - area[:-2, 1:-1]

    def average(a):
        s = np.pad(a.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        return (s[3:, 3:] - s[3:, :-3] - s[:-3, 3:] + s[:-3, :-3]) / 9

    a, b, c = average(gx * gx), average(gy * gy), average(gx * gy)
    score = a + b - 0.88 * np.sqrt((a - b) ** 2 + 4 * c * c)
    xp = np.linspace(0, score.shape[1], nx + 1, dtype=int)
    yp = np.linspace(0, score.shape[0], ny + 1, dtype=int)
    points = []
    for y, v in itertools.pairwise(yp):
        for x, u in itertools.pairwise(xp):
            tile = score[y:v, x:u]
            if tile.size and tile.max() >= 12:
                yy, xx = np.unravel_index(tile.argmax(), tile.shape)
                points.append([x + xx, y + yy])
    if len(points) < 4:
        raise ValueError("too few textured cells")
    return np.asarray(points) + lower


def _blocks(src, dst, points, guess):
    center = np.rint(points + guess).astype(int)
    for step, radius in [(4, 5), (2, 2), (1, 2)]:
        stencil = _offsets(4, step)
        ref = _sample(src, points, stencil)
        offsets = _offsets(radius, step)
        q = center[:, None] + offsets
        err = _cost(ref[:, None], _sample(dst, q, stencil))
        best = err.argmin(axis=1)
        center += offsets[best]
    return center, err.min(axis=1)


def correspondences(prev, curr, grid, step, pad):
    """Reject matches that do not return to their starting point in the reverse search."""
    pts = _features(prev, grid, pad)
    q, err = _blocks(prev, curr, pts, step)
    back, rev = _blocks(curr, prev, q, -step)
    keep = (np.linalg.norm(back - pts, axis=1) <= 2) & (np.maximum(err, rev) < 0.55)
    keep &= ((q >= 0) & (q < [prev.shape[1], prev.shape[0]])).all(1)
    if keep.sum() < max(4, len(pts) * 0.2):
        raise ValueError(f"lost matches ({keep.sum()}/{len(pts)})")
    return pts[keep] + 0.5, (q - pts)[keep], len(pts)


def _weights(query, points, scale):
    d = ((query.reshape(-1, 1, 2) - points) / scale) ** 2
    w = 1 / (1 + d.sum(2)) ** 2
    return w / w.sum(1, keepdims=True)


def _step(grid, points, vectors):
    """Robust global motion plus a regularized local displacement field."""
    median = np.median(vectors, axis=0)
    dev = np.linalg.norm(vectors - median, axis=1)
    residual = (vectors - median) * np.minimum(1, (2 + 2 * np.median(dev)) / np.maximum(dev, 1e-6))[:, None]
    dims = np.ptp(grid, axis=(0, 1))
    weights = _weights(grid, points, np.maximum(16, dims * 0.24))
    return np.broadcast_to(median, grid.shape), median + (weights @ residual).reshape(grid.shape)


def _integrate(grids, steps):
    offsets = np.cumsum(np.stack([np.zeros_like(grids[0]), *steps]), axis=0)
    u = np.linspace(0, 1, len(grids))[:, None, None, None]
    return grids + offsets - u * offsets[-1]


def mesh_paths(grids, pairs):
    """Rank interpolation, translation and local motion by unused spatial matches per step."""
    fit = []
    tests = []
    records = []
    for grid, (p, v, n) in zip(grids, pairs):
        # Keep a spatially distributed subset entirely out of the flow fit.
        test = np.arange(len(p)) % 4 == 1
        fit.append(_step(grid, p[~test], v[~test]))
        tests.append((p[test], v[test]))
        records.append({"tested": n, "matched": len(p), "validation": int(test.sum())})
    paths = {
        "linear": grids,
        "translation": _integrate(grids, [f[0] for f in fit]),
        "deform": _integrate(grids, [f[1] for f in fit]),
    }
    losses = {name: [] for name in paths}
    for j, (p, v) in enumerate(tests):
        vertices = grids[j].reshape(-1, 2)
        weights = _weights(p, vertices, np.maximum(4, np.ptp(vertices, axis=0) * 0.08))
        for name, path in paths.items():
            pred = weights @ (path[j + 1] - path[j]).reshape(-1, 2)
            losses[name].append(float(np.median(np.linalg.norm(pred - v, axis=1))))
    return paths, losses, records


def _lattice(interleaved):
    lattice = _offsets(6, 1)
    return lattice[(lattice < 6).all(1)] + 0.5 if interleaved else lattice


def _stencil(pose, *, interleaved=False):
    """Sample a rotated patch and its immediate context at a consistent scale."""
    _, _, w, h, angle = pose
    c, s = np.cos(np.deg2rad(angle)), np.sin(np.deg2rad(angle))
    # Sample the half-step between fitting points for a second check. On small
    # targets the two grids may coincide at some pixels after rounding.
    return np.rint((_lattice(interleaved) * 0.09 * [w, h]) @ np.array([[c, s], [-s, c]])).astype(int)


def patch_window(image, pose, radius):
    half = int(np.ceil(np.hypot(*pose[2:4]) * 0.6)) + radius + 2
    x, y = np.rint(pose[:2]).astype(int)
    x0, y0 = max(0, x - half), max(0, y - half)
    return image[y0 : y + half + 1, x0 : x + half + 1].copy(), np.array([x0, y0])


def _appearance(a, b, *, interleaved=False):
    # Evaluate the centre separately so a moving background edge cannot dominate a small detail.
    inside = (np.abs(_lattice(interleaved)) <= 3).all(axis=1)
    return 0.38 * _cost(a, b) + 0.62 * _cost(a[..., inside], b[..., inside])


def _proposals(window, pose, refs, radius):
    """Find two distinct matches per endpoint, refining a coarse search at pixel scale."""
    crop, origin = window
    pat = _stencil(pose)
    center = np.rint(pose[:2] - origin).astype(int)
    step = max(1, min(int(min(pose[2:4]) / 9), 4))
    offsets = _offsets(radius // step, step)
    # A small patch at a wide radius can have tens of thousands of proposals.
    scores = np.concatenate(
        [
            _appearance(refs[:, None], _sample(crop, center + group, pat))
            for group in np.array_split(offsets, (len(offsets) + 2047) // 2048)
        ],
        axis=1,
    )
    candidates = [np.zeros(2, int)]
    for row in scores:
        best = offsets[row.argmin()]
        far = np.linalg.norm(offsets - best, axis=1) > min(pose[2:4]) * 0.3
        candidates.append(best)
        if far.any():
            candidates.append(offsets[far][row[far].argmin()])
    points = (np.array(candidates)[:, None] + _offsets(step - 1, 1)).reshape(-1, 2)
    # Enforce the radius relative to the fractional guide, before rounding it to pixels.
    inside = (abs(center + points + origin - pose[:2]) <= radius).all(1)
    points = np.unique(points[inside], axis=0)
    samples = _sample(crop, center + points, pat)
    score = _appearance(refs[:, None], samples)
    # Carry distinct hypotheses into the temporal pass. Include the linear guide.
    take = {np.linalg.norm(points, axis=1).argmin()}
    for row in score:
        nearest = row.argmin()
        take.add(nearest)
        far = np.linalg.norm(points - points[nearest], axis=1) > min(pose[2:4]) * 0.3
        if far.any():
            take.add(np.flatnonzero(far)[row[far].argmin()])
    idx = sorted(take)
    return center + points[idx] + origin, samples[idx], score[:, idx]


def template_path(poses, windows, radius):
    """Provisional minimum-cost path. The recovery pass checks it before use."""

    def reference(i):
        im, origin = windows[i]
        return _sample(im, poses[i, :2] - origin, _stencil(poses[i]))

    refs = np.stack([reference(0), reference(-1)])
    if refs.std(axis=1).min() < 2:
        raise ValueError("flat tracking reference; select a textured area")
    last = len(poses) - 1
    previous, samples, cost = poses[0:1, :2], refs[:1], np.zeros(1)
    states = []
    for i in range(1, last + 1):
        pose = poses[i]
        if i == last:
            points, cur, loss = poses[-1:, :2], refs[-1:], np.zeros((2, 1))
        else:
            points, cur, loss = _proposals(windows[i], pose, refs, radius)
        u = i / last
        unary = 0.65 * loss.min(0) + 0.35 * (loss[0] * (1 - u) + loss[1] * u)
        unary += 0.07 * (np.linalg.norm(points - pose[:2], axis=1) / radius) ** 2
        shift = points[:, None] - previous - (pose[:2] - poses[i - 1, :2])
        jump = np.linalg.norm(shift, axis=2) / min(pose[2:4])
        transition = _appearance(cur[:, None], samples)
        value = cost + transition + 0.60 * jump**2
        parent = value.argmin(1)
        idx = np.arange(len(cur)), parent
        states.append((points, parent, unary, transition[idx], loss.min(0), jump[idx]))
        previous, samples, cost = points, cur, unary + value.min(1)
    path = poses.copy()
    picked = 0
    records = []
    for i in range(last, 0, -1):
        points, parent, unary, adj, best, jump = states[i - 1]
        path[i, :2] = points[picked]
        records.append(
            {
                "options": len(points),
                "anchor_error": float(unary[picked]),
                "match_error": float(best[picked]),
                "step_error": float(adj[picked]),
                "relative_jump": float(jump[picked]),
            }
        )
        picked = parent[picked]
    return path, records[::-1]
