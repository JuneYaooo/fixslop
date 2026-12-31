"""Double-check suspicious template tracks against the original neighbouring frames."""

from __future__ import annotations

import numpy as np

from . import motion

# A noisy direct observation gets less weight than a short sequence of
# mutually consistent displacements. Keep the two manual endpoints fixed.
_ANCHOR_WEIGHT = 0.04


def _samples(windows, path, *, interleaved=False):
    return np.stack(
        [
            motion._sample(im, pose[:2] - origin, motion._stencil(pose, interleaved=interleaved))
            for (im, origin), pose in zip(windows, path)
        ]
    )


def _refresh(windows, guide, path, radius):
    """Rematch i to i+1 and i+1 to i separately, without propagating either prediction."""
    samples = _samples(windows, path)
    vectors = np.empty((len(path) - 1, 2, 2))
    errors = np.empty((len(path) - 1, 2))
    for i in range(len(path) - 1):
        for side, (a, b) in enumerate(((i, i + 1), (i + 1, i))):
            points, _, loss = motion._proposals(windows[b], guide[b], samples[a : a + 1], radius)
            delta = points - path[a, :2]
            distance = np.linalg.norm(delta, axis=1) / min(guide[b, 2:4])
            pick = (loss[0] + _ANCHOR_WEIGHT * distance**2).argmin()
            vectors[i, side] = delta[pick] * (b - a)
            errors[i, side] = loss[0, pick]
    return vectors, errors


def _solve(diagonal, off, rhs):
    """Thomas algorithm for both coordinates of a positive definite tridiagonal system."""
    rhs = rhs.copy()
    for i, v in enumerate(off):
        factor = v / diagonal[i]
        diagonal[i + 1] -= factor * v
        rhs[i + 1] -= factor * rhs[i]
    rhs[-1] /= diagonal[-1]
    for i in range(len(off) - 1, -1, -1):
        rhs[i] = (rhs[i] - off[i] * rhs[i + 1]) / diagonal[i]
    return rhs


def _refit(path, vectors, errors):
    """Fit corrections to the measured velocity, robustly downweighting displaced centres."""
    disagreement = np.linalg.norm(vectors[:, 0] - vectors[:, 1], axis=1)
    weight = 1 / ((1 + (disagreement / 4) ** 2) * (1 + 4 * errors.mean(1)))
    residual = vectors.mean(1) - np.diff(path[:, :2], axis=0)
    force = weight[:, None] * residual
    rhs = force[:-1] - force[1:]
    scale = np.maximum(1, 0.05 * path[1:-1, 2:4].min(1))
    correction = np.zeros_like(rhs)
    for _ in range(5):
        distance = np.linalg.norm(correction, axis=1)
        prior = _ANCHOR_WEIGHT / (1 + (distance / scale) ** 2)
        correction = _solve(weight[:-1] + weight[1:] + prior, -weight[1:-1], rhs)
    trial = path.copy()
    trial[1:-1, :2] += correction
    return trial


def _measure(windows, path, *, interleaved):
    s = _samples(windows, path, interleaved=interleaved)
    adj = motion._appearance(s[1:], s[:-1], interleaved=interleaved)
    refs = motion._appearance(s[[0, -1], None], s[None, 1:], interleaved=interleaved)
    return adj, refs


def _audit(windows, path, guide, vectors, errors, radius, start):
    """Validate on offset samples as well as the original lattice. Never exempt an unseen jump."""
    delta = path[:, :2] - guide[:, :2]
    if abs(delta).max() > radius:
        raise ValueError("displacement exceeds radius")
    scale = guide[1:, 2:4].min(1)
    jump = np.linalg.norm(np.diff(delta, axis=0), axis=1) / scale
    adj, refs = _measure(windows, path, interleaved=False)
    check, anchor = _measure(windows, path, interleaved=True)
    motion_error = np.linalg.norm(vectors - np.diff(path[:, :2], axis=0)[:, None], axis=2).max(1)
    # Large real movements are possible. Both searches must account for them,
    # and the fresh neighbouring templates must also agree in appearance.
    tolerance = np.maximum(2, 0.10 * scale)
    consistent = (np.linalg.norm(vectors[:, 0] - vectors[:, 1], axis=1) <= tolerance) & (errors.max(1) < 0.35)
    supported = consistent & (motion_error <= tolerance) & (check < 0.35)
    bad = ((jump > 1) & ~supported) | (adj > 0.85) | (refs.min(0) > 0.75)
    bad |= (check > 0.85) | (anchor.min(0) > 0.75)
    # Do not roll back to a known slip just because the new path went out of bounds.
    bad |= consistent & (motion_error > 2 * tolerance)
    if bad.any():
        f = start + int(np.flatnonzero(bad)[0])
        raise ValueError(f"unverified motion between frames {f} and {f + 1}")
    score = check**2 + _ANCHOR_WEIGHT * anchor.min(0) ** 2
    u = np.arange(1, len(path)) / (len(path) - 1)
    unary = 0.65 * refs.min(0) + 0.35 * ((1 - u) * refs[0] + u * refs[1])
    unary[-1] = 0
    records = [
        {
            "anchor_error": float(unary[i]),
            "match_error": float(refs[:, i].min()),
            "step_error": float(adj[i]),
            "relative_jump": float(jump[i]),
            "motion_error_px": float(motion_error[i]),
            "confirmed_jump": bool(jump[i] > 1),
        }
        for i in range(len(jump))
    ]
    return score, records


def recover(guide, windows, radius, start, guard):
    """Retain the direct path unless fresh, independent checks justify replacing it."""
    direct, steps = motion.template_path(guide, windows, radius)
    errors = np.array([r["step_error"] for r in steps])
    middle = np.median(errors)
    spike = max(0.15, middle + 4 * np.median(abs(errors - middle)))
    flags = [
        start + i
        for i, row in enumerate(steps, 1)
        if row["relative_jump"] > 1 or row["match_error"] > 0.75 or row["step_error"] > min(0.85, spike)
    ]
    if not flags:
        for pose in direct:
            guard(pose)
        return direct, steps, {"status": "stable", "flagged": []}

    vectors, costs = _refresh(windows, guide, direct, radius)
    trials = {"original": direct, "refit": _refit(direct, vectors, costs)}
    viable, rejected = {}, {}
    for name, path in trials.items():
        try:
            for pose in path:
                guard(pose)
            viable[name] = _audit(windows, path, guide, vectors, costs, radius, start)
        except ValueError as exc:
            rejected[name] = str(exc)
    if not viable:
        raise ValueError(f"lost template; add an anchor ({rejected})")
    best = next(iter(viable))
    if len(viable) == 2 and motion.improves(viable["original"][0], viable["refit"][0]):
        best = "refit"
    selected = trials[best]
    result = viable[best][1]
    for i, record in enumerate(result):
        record.update(
            options=steps[i]["options"],
            original_center=direct[i + 1, :2].tolist(),
            original_step_error=steps[i]["step_error"],
            neighbours=[start + i, start + i + 1],
            forward=vectors[i, 0].tolist(),
            backward=vectors[i, 1].tolist(),
            match_costs=costs[i].tolist(),
        )
    shifts = np.linalg.norm(selected[:, :2] - direct[:, :2], axis=1)
    meta = {
        "status": "recovered" if best == "refit" else "retained",
        "flagged": flags,
        "scores": {key: float(value[0].mean()) for key, value in viable.items()},
        "rejected": rejected,
        "max_correction_px": float(shifts.max()),
        "peak_frame": start + int(shifts.argmax()) if shifts.max() > 0 else None,
    }
    return selected, result, meta
