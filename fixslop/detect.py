"""Deterministic defect detectors. Precision first: uncertain findings are never auto-fixable."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

import numpy as np

Planes = tuple[np.ndarray, np.ndarray, np.ndarray]  # Y, U, V

AUTO_CONFIDENCE = 0.80
MAX_BAD_SEGMENT = 12
INTERPOLATE_MAX = 3


@dataclass
class Finding:
    defect: str
    start: int  # inclusive frame
    end: int  # exclusive frame
    confidence: float
    evidence: dict = field(default_factory=dict)
    method: str = ""
    level: int = 0
    alternatives: list[str] = field(default_factory=list)
    params: dict = field(default_factory=dict)
    id: str = ""

    @property
    def auto_ok(self) -> bool:
        return self.confidence >= AUTO_CONFIDENCE and not self.evidence.get("force_confirm", False)


@dataclass
class Signals:
    n: int
    small: np.ndarray
    means: np.ndarray  # (n, 3) Y, U, V
    stds: np.ndarray  # (n,) Y std on the small frame
    diff: np.ndarray  # diff[i] = MAD(i-1, i), diff[0] = 0
    ncc: np.ndarray  # ncc[i] = motion- and tint-tolerant structure similarity(i-1, i), ncc[0] = 1
    grid: np.ndarray  # (n, 9, 16, 3) block means of Y, U, V


def _downscale(y: np.ndarray, target: int = 160) -> np.ndarray:
    f = max(1, y.shape[1] // target)
    h, w = y.shape[0] // f, y.shape[1] // f
    if f == 1:
        return y.astype(np.float32)
    return y[: h * f, : w * f].reshape(h, f, w, f).mean(axis=(1, 3), dtype=np.float32)


def _edges(y: np.ndarray) -> np.ndarray:
    gx = np.abs(np.diff(y, axis=1, append=y[:, -1:]))
    gy = np.abs(np.diff(y, axis=0, append=y[-1:, :]))
    return (gx + gy).astype(np.float32)


def _plain_ncc(a: np.ndarray, b: np.ndarray) -> float:
    sa, sb = float(a.std()), float(b.std())
    if sa < 1e-3 or sb < 1e-3:
        return 0.0
    return float(((a - a.mean()) * (b - b.mean())).mean() / (sa * sb))


def _best_shift(a: np.ndarray, b: np.ndarray) -> tuple[int, int]:
    """Global translation of b relative to a, by phase correlation."""
    fa = np.fft.rfft2(a - a.mean())
    fb = np.fft.rfft2(b - b.mean())
    cross = fa * np.conj(fb)
    cross /= np.maximum(np.abs(cross), 1e-6)
    corr = np.fft.irfft2(cross, s=a.shape)
    dy, dx = np.unravel_index(int(np.argmax(corr)), corr.shape)
    h, w = a.shape
    return (int(dy) - h if dy > h // 2 else int(dy), int(dx) - w if dx > w // 2 else int(dx))


def _blur(x: np.ndarray) -> np.ndarray:
    out = x
    for axis in (0, 1):
        out = (np.roll(out, 1, axis) + 2 * out + np.roll(out, -1, axis)) / 4
    return out


def ncc(a: np.ndarray, b: np.ndarray) -> float:
    """Structure similarity of two luma frames, tolerant to global motion, gain and tint.

    Aligns by phase correlation, then takes the better of luma NCC and edge-map NCC
    (a per-channel tint can reshape luma while edges stay put). Flat frames only match
    other flat frames of similar brightness.
    """
    flat_a, flat_b = float(a.std()) < 3.0, float(b.std()) < 3.0
    if flat_a and flat_b:
        return 1.0 if abs(float(a.mean()) - float(b.mean())) < 6 else 0.0
    if flat_a or flat_b:
        return 0.0
    sa, sb = _blur(a), _blur(b)
    ea, eb = _blur(_edges(sa)), _blur(_edges(sb))
    dy, dx = _best_shift(sa, sb)
    h, w = a.shape
    best = max(_plain_ncc(sa, sb), _plain_ncc(ea, eb))
    if abs(dy) <= h * 0.4 and abs(dx) <= w * 0.4:
        ya, yb = max(dy, 0), max(-dy, 0)
        xa, xb = max(dx, 0), max(-dx, 0)
        oh, ow = h - abs(dy), w - abs(dx)
        ca, cb = (ya, ya + oh, xa, xa + ow), (yb, yb + oh, xb, xb + ow)
        best = max(best, _plain_ncc(sa[ca[0]:ca[1], ca[2]:ca[3]], sb[cb[0]:cb[1], cb[2]:cb[3]]),
                   _plain_ncc(ea[ca[0]:ca[1], ca[2]:ca[3]], eb[cb[0]:cb[1], cb[2]:cb[3]]))
    return best


def _grid(plane: np.ndarray, rows: int = 9, cols: int = 16) -> np.ndarray:
    h, w = plane.shape
    ys = (np.arange(rows + 1) * h) // rows
    xs = (np.arange(cols + 1) * w) // cols
    integral = np.zeros((h + 1, w + 1), dtype=np.float64)
    integral[1:, 1:] = plane.astype(np.float64).cumsum(0).cumsum(1)
    total = integral[ys[1:]][:, xs[1:]] - integral[ys[:-1]][:, xs[1:]] - integral[ys[1:]][:, xs[:-1]] + integral[ys[:-1]][:, xs[:-1]]
    area = (ys[1:] - ys[:-1])[:, None] * (xs[1:] - xs[:-1])[None, :]
    return (total / area).astype(np.float32)


def compute_signals(frames: Iterable[Planes], expected: int = 0) -> Signals:
    """Signals of a film read once, in order. `expected` frames sizes the arrays; it may be wrong."""
    n = 0
    small = means = grid = None
    for y, u, v in frames:
        if small is None:
            room = max(expected, 256)
            small = np.empty((room, *_downscale(y).shape), dtype=np.float32)
            means = np.empty((room, 3), dtype=np.float32)
            grid = np.empty((room, 9, 16, 3), dtype=np.float32)
        elif n == len(small):
            small, means, grid = (np.concatenate([x, np.empty_like(x)]) for x in (small, means, grid))
        _measure(small, means, grid, n, (y, u, v))
        n += 1
    if small is None:
        raise ValueError("no frames")
    sig = Signals(n, small[:n], means[:n], np.empty(n, dtype=np.float32), np.zeros(n, dtype=np.float32),
                  np.ones(n, dtype=np.float32), grid[:n])
    _compare(sig, range(n))
    return sig


def update_signals(sig: Signals, frames: dict[int, Planes]) -> None:
    """Measure again the frames that changed; the result equals reading the whole film again."""
    for i, planes in frames.items():
        _measure(sig.small, sig.means, sig.grid, i, planes)
    _compare(sig, frames)


def _measure(small: np.ndarray, means: np.ndarray, grid: np.ndarray, i: int, planes: Planes) -> None:
    small[i] = _downscale(planes[0])
    means[i] = [p.mean() for p in planes]
    for k, plane in enumerate(planes):
        grid[i, ..., k] = _grid(plane)


def _compare(sig: Signals, changed: Iterable[int]) -> None:
    changed = set(changed)
    for i in changed:
        sig.stds[i] = sig.small[i : i + 1].std(axis=(1, 2))[0]
    for i in changed | {i + 1 for i in changed}:
        if 0 < i < sig.n:
            sig.diff[i] = float(np.abs(sig.small[i] - sig.small[i - 1]).mean())
            sig.ncc[i] = ncc(sig.small[i - 1], sig.small[i])


def _local_median(x: np.ndarray, i: int, radius: int = 8, exclude: int = 1) -> float:
    lo, hi = max(0, i - radius), min(len(x), i + radius + 1)
    vals = [x[j] for j in range(lo, hi) if abs(j - i) > exclude]
    return float(np.median(vals)) if vals else float(x[i])


def _median_filter(x: np.ndarray, radius: int) -> np.ndarray:
    return np.array([np.median(x[max(0, i - radius) : i + radius + 1]) for i in range(len(x))], dtype=np.float32)


def _flicker_baseline(y: np.ndarray) -> np.ndarray:
    """Local brightness with period-2 alternation averaged out before the median."""
    if len(y) < 4:
        return y.astype(np.float32)
    paired = np.convolve(np.pad(y, 2, mode="edge"), np.ones(4) / 4, mode="same")[2:-2]
    return _median_filter(paired, 6)


def _score(value: float, low: float, high: float) -> float:
    return float(np.clip((value - low) / (high - low), 0.0, 1.0))


def _local_low(x: np.ndarray, i: int, radius: int = 12, exclude: int = 1) -> float:
    """Robust motion baseline: a low percentile, so a burst of bad frames cannot raise it."""
    lo, hi = max(1, i - radius), min(len(x), i + radius + 1)
    vals = [x[j] for j in range(lo, hi) if abs(j - i) > exclude]
    return float(np.percentile(vals, 30)) if vals else float(x[i])


def find_spikes(sig: Signals) -> list[int]:
    return [i for i in range(1, sig.n) if sig.diff[i] >= max(5.0, 2.5 * _local_low(sig.diff, i))]


def find_structure_breaks(sig: Signals) -> list[int]:
    out = []
    for i in find_spikes(sig):
        if sig.ncc[i] < min(0.8, _local_median(sig.ncc[1:], i - 1) - 0.15) and not _tint_like(sig, i):
            out.append(i)
    return out


def _mad(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.abs(a - b).mean())


def _tint_like(sig: Signals, a: int) -> bool:
    """The frame kept its edges in place, so this is a color/exposure change, not garbage."""
    prev, cur = sig.small[a - 1], sig.small[a]
    gain = float(prev.mean()) / max(float(cur.mean()), 1.0)
    if 0.6 <= gain <= 1.6 and _mad(cur * gain, prev) <= 0.5 * max(_mad(cur, prev), 1e-3):
        return True
    return _plain_ncc(_blur(_edges(_blur(prev))), _blur(_edges(_blur(cur)))) >= 0.8


def detect_bad_segments(sig: Signals, spikes: list[int], breaks: list[int]) -> tuple[list[Finding], list[int]]:
    """A B A pattern: content breaks for a few frames, then returns to what was there."""
    findings: list[Finding] = []
    used: set[int] = set()
    for idx, a in enumerate(spikes):
        if a in used or a < 1 or _tint_like(sig, a):
            continue
        for b in spikes[idx + 1 :]:
            if b - a > MAX_BAD_SEGMENT:
                break
            if b >= sig.n:
                break
            ret = ncc(sig.small[a - 1], sig.small[b])
            into = ncc(sig.small[a - 1], sig.small[a])
            d_ret = _mad(sig.small[a - 1], sig.small[b])
            d_edge = min(float(sig.diff[a]), float(sig.diff[b]))
            returned = (ret >= 0.4 and ret >= into + 0.25) or d_ret <= 0.6 * d_edge
            if not returned:
                continue
            length = b - a
            flat = bool(np.any(sig.stds[a:b] < 3.0))
            spike = d_edge / max(_local_low(sig.diff, a), 0.5)
            closeness = 1.0 - d_ret / max(d_edge, 1e-3)
            conf = 0.45 + 0.30 * _score(closeness, 0.5, 0.85) + 0.25 * _score(spike, 3.5, 10.0)
            evidence = {"return_similarity": round(ret, 3), "return_closeness": round(closeness, 3),
                        "spike_ratio": round(spike, 2)}
            if flat:
                conf = min(conf, 0.70)
                evidence["flat_frame"] = "could be an intentional dip or flash"
            if ret < 0.6 and d_ret > 0.6 * d_edge:
                conf = min(conf, 0.75)
            interior = [j for j in spikes if a < j < b]
            if length >= 4 and len(interior) < length - 2:
                conf = min(conf, 0.65)
                evidence["force_confirm"] = True
                evidence["why_confirm"] = "coherent short insert; may be a deliberate cutaway"
            method = "interpolate" if length <= INTERPOLATE_MAX else "retime_bridge"
            findings.append(Finding(
                "glitch_frames", a, b, round(conf, 3), evidence, method,
                1 if method == "interpolate" else 0,
                ["cut"] if method == "interpolate" else ["cut", "interpolate"],
            ))
            used.update(j for j in spikes if a <= j <= b)
            break
    return findings, [c for c in breaks if c not in used]


def shots_from_cuts(n: int, cuts: list[int]) -> list[tuple[int, int]]:
    edges = [0, *sorted(cuts), n]
    return [(edges[i], edges[i + 1]) for i in range(len(edges) - 1) if edges[i + 1] > edges[i]]


def _mask(n: int, findings: list[Finding], pad: int = 1) -> np.ndarray:
    mask = np.zeros(n, dtype=bool)
    for f in findings:
        mask[max(0, f.start - pad) : min(n, f.end + pad)] = True
    return mask


def detect_luma_events(sig: Signals, shots: list[tuple[int, int]], blocked: np.ndarray) -> list[Finding]:
    """Flicker (alternating global gain) and short flashes that keep image structure."""
    out: list[Finding] = []
    for s, e in shots:
        if e - s < 10:
            continue
        y = sig.means[s:e, 0].astype(np.float64)
        base = _flicker_baseline(y)
        r = y - base
        hot = (np.abs(r) >= 1.6) & ~blocked[s:e]
        idx = np.flatnonzero(hot)
        if idx.size == 0:
            continue
        spans: list[list[int]] = [[int(idx[0]), int(idx[0]) + 1]]
        for j in idx[1:]:
            if j - spans[-1][1] <= 3:
                spans[-1][1] = int(j) + 1
            else:
                spans.append([int(j), int(j) + 1])
        for a, b in spans:
            seg = r[a:b]
            signs = np.sign(seg[np.abs(seg) >= 0.8])
            changes = int(np.sum(signs[1:] != signs[:-1])) if signs.size > 1 else 0
            gain_gain = _gain_explains(sig, s + a, s + b, base[a:b])
            rms = float(np.sqrt(np.mean(seg**2)))
            # Median, not min: one bad alignment must not veto a whole flicker span.
            structure = float(np.median(sig.ncc[s + a + 1 : s + b])) if b - a > 1 else float(sig.ncc[s + a])
            if b - a >= 5 and changes >= 3:
                strong_alternation = changes >= 6 and rms >= 2.5  # survives heavy grain
                if (gain_gain < 0.15 and not strong_alternation) or structure < 0.6:
                    continue
                conf = 0.40 + 0.25 * _score(changes, 3, 8) + 0.20 * _score(rms, 1.6, 5.0) + 0.15 * _score(gain_gain, 0.15, 0.5)
                out.append(Finding(
                    "flicker", s + a, s + b, round(conf, 3),
                    {"luma_rms": round(rms, 2), "sign_changes": changes, "gain_explained": round(gain_gain, 3)},
                    "deflicker", 1, [],
                    {"targets": [round(float(v), 3) for v in base[a:b]]},
                ))
            elif b - a <= 3 and float(np.max(np.abs(seg))) >= 6.0 and structure >= 0.6 and _returns(y, a, b):
                conf = 0.35 + 0.30 * _score(float(np.max(np.abs(seg))), 6, 30)
                out.append(Finding(
                    "flash", s + a, s + b, round(min(conf, 0.65), 3),
                    {"peak_luma_delta": round(float(np.max(np.abs(seg))), 2), "force_confirm": True,
                     "why_confirm": "a short flash may be intentional"},
                    "deflicker", 1, ["interpolate"],
                    {"targets": [round(float(v), 3) for v in base[a:b]]},
                ))
    return out


def _returns(y: np.ndarray, a: int, b: int) -> bool:
    """A flash comes back to where it started; a fade or ramp does not."""
    if a < 1 or b >= len(y):
        return False
    peak = float(np.max(np.abs(y[a:b] - y[a - 1])))
    return abs(float(y[b] - y[a - 1])) < 0.35 * peak


def _gain_explains(sig: Signals, a: int, b: int, targets: np.ndarray) -> float:
    """Fraction of frame-to-frame difference removed by a pure global gain."""
    before, after = 0.0, 0.0
    for k, i in enumerate(range(a, b)):
        if i == 0:
            continue
        prev = sig.small[i - 1]
        prev_t = targets[k - 1] if k > 0 else sig.means[i - 1, 0]
        prev_fixed = prev * (prev_t / max(sig.means[i - 1, 0], 1.0))
        cur_fixed = sig.small[i] * (targets[k] / max(sig.means[i, 0], 1.0))
        before += float(np.abs(sig.small[i] - prev).mean())
        after += float(np.abs(cur_fixed - prev_fixed).mean())
    return 0.0 if before <= 1e-6 else max(0.0, 1.0 - after / before)


def _block_coherence(sig: Signals, i: int, k: int, delta: np.ndarray) -> float:
    """Share of image blocks that moved with the global color step (rejects local objects)."""
    pre = np.median(sig.grid[max(0, i - k) : i], axis=0)
    post = np.median(sig.grid[i : i + k], axis=0)
    channel = int(np.argmax(np.abs(delta) / np.array([8.0, 3.5, 3.5])))
    change = (post - pre)[..., channel]
    target = float(delta[channel])
    if abs(target) < 1e-3:
        return 0.0
    return float(np.mean(change * np.sign(target) >= 0.4 * abs(target)))


def detect_color_jumps(sig: Signals, shots: list[tuple[int, int]], blocked: np.ndarray) -> list[Finding]:
    """A one-frame step in color/exposure that persists while structure is unchanged."""
    out: list[Finding] = []
    k = 4
    for s, e in shots:
        if e - s < 2 * k + 2:
            continue
        m = sig.means[s:e].astype(np.float64)
        steps: list[tuple[int, np.ndarray]] = []
        i = k
        while i <= (e - s) - k:
            if blocked[s + i - k : s + i + k].any():
                i += 1
                continue
            pre, post = np.median(m[i - k : i], axis=0), np.median(m[i : i + k], axis=0)
            delta = post - pre
            jump = m[i] - m[i - 1]
            strength = max(abs(delta[0]) / 8.0, abs(delta[1]) / 3.5, abs(delta[2]) / 3.5)
            if strength >= 1.0 and float(np.abs(jump).sum()) >= 0.7 * float(np.abs(delta).sum()):
                spread = float(np.abs(m[i - k : i] - pre).max() + np.abs(m[i : i + k] - post).max())
                coherent = _block_coherence(sig, s + i, k, delta)
                if spread < 0.6 * float(np.abs(delta).max()) and sig.ncc[s + i] >= 0.3 and coherent >= 0.7:
                    steps.append((i, delta))
                    i += k
                    continue
            i += 1
        used = set()
        for idx, (a, delta) in enumerate(steps):
            if idx in used:
                continue
            end = e - s
            for jdx in range(idx + 1, len(steps)):
                if float(np.abs(steps[jdx][1] + delta).sum()) < 0.5 * float(np.abs(delta).sum()):
                    end = steps[jdx][0]
                    used.add(jdx)
                    break
            if end - a < 4:
                continue
            strength = max(abs(delta[0]) / 8.0, abs(delta[1]) / 3.5, abs(delta[2]) / 3.5)
            structure = float(sig.ncc[s + a])
            bounded = end < e - s
            conf = 0.45 + 0.20 * _score(strength, 1.0, 3.0) + 0.20 * _score(structure, 0.3, 0.9) + (0.15 if bounded else 0.05)
            evidence = {
                "delta_yuv": [round(float(v), 2) for v in delta],
                "structure_similarity": round(structure, 3),
                "returns_to_original": bounded,
            }
            if not bounded:
                evidence["force_confirm"] = True
                evidence["why_confirm"] = "no return to the earlier grade; may be a deliberate change"
            out.append(Finding("color_jump", s + a, s + end, round(conf, 3), evidence, "color_match", 1, []))
    return out


def detect_dropped(sig: Signals, shots: list[tuple[int, int]], blocked: np.ndarray) -> list[Finding]:
    """Repeated frames inside moving footage, confirmed by a motion catch-up afterward."""
    out: list[Finding] = []
    for s, e in shots:
        if e - s < 8:
            continue
        shot_diff = sig.diff[s + 1 : e]
        shot_med = float(np.median(shot_diff))
        if shot_med < 0.8:
            continue
        # Regular low-motion cadence (animation on twos, slow pans) is not a defect.
        cadence = float(np.mean(shot_diff < 0.35 * shot_med))
        i = s + 1
        while i < e:
            if blocked[i]:
                i += 1
                continue
            med = _local_median(sig.diff, i, radius=8, exclude=2)
            if med < 0.8 or sig.diff[i] >= 0.12 * med:
                i += 1
                continue
            j = i
            while j + 1 < e and sig.diff[j + 1] < 0.12 * med:
                j += 1
            length = j - i + 1
            if j + 1 >= e or i - 1 <= s:
                i = j + 1
                continue
            before = float(sig.diff[i - 1])
            after = float(sig.diff[j + 1])
            catch_up = after / max(med, 1e-3)
            long_hold = length >= 6
            short_ok = cadence <= 0.12 and before >= 0.6 * med and catch_up >= 1.4
            if not (short_ok or long_hold):
                i = j + 1
                continue
            conf = 0.45 + 0.35 * _score(catch_up, 1.4, 2.2) + 0.20 * _score(med, 0.8, 2.5)
            evidence = {"local_motion": round(med, 3), "repeat_diff": round(float(sig.diff[i]), 3),
                        "catch_up_ratio": round(catch_up, 2), "low_motion_cadence": round(cadence, 3)}
            if long_hold:
                conf = min(conf, 0.6)
                evidence["force_confirm"] = True
                evidence["why_confirm"] = "a long freeze may be an intentional hold"
            method = "interpolate" if length <= INTERPOLATE_MAX else "retime_bridge"
            out.append(Finding("dropped_frames", i, j + 1, round(conf, 3), evidence, method,
                               1 if method == "interpolate" else 0, ["cut"]))
            i = j + 2
    return out


def detect_audio_offset(sig: Signals, audio: np.ndarray | None, sample_rate: int | None, fps: float,
                        blocked: np.ndarray, max_seconds: float = 0.5) -> list[Finding]:
    """Constant A/V offset by correlating visual events with audio onsets.

    Assumes visible events make sounds. Abstains (returns nothing) when evidence is weak.
    """
    if audio is None or sample_rate is None or audio.size == 0 or sig.n < 24:
        return []
    mono = audio.mean(axis=1) if audio.ndim == 2 else audio
    hop = sample_rate / fps
    n = min(sig.n, int(len(mono) / hop))
    if n < 24:
        return []
    env = np.array([np.sqrt(np.mean(mono[int(i * hop) : max(int((i + 1) * hop), int(i * hop) + 1)] ** 2))
                    for i in range(n)])
    if env.max() < 1e-3:
        return []
    log_env = np.log(env + 1e-3)
    audio_on = np.maximum(np.diff(log_env, prepend=log_env[0]), 0)
    rises = np.maximum(np.diff(sig.grid[:n, ..., 0], axis=0, prepend=sig.grid[:1, ..., 0]), 0).reshape(n, -1)
    top = np.sort(rises, axis=1)[:, -3:].sum(axis=1).astype(np.float64)
    vis = np.maximum(top - _median_filter(top, 6), 0)
    vis[blocked[:n]] = 0
    audio_on[:3] = 0  # the first onset is just the clip starting
    audio_on = _keep_peaks(audio_on)
    vis = _keep_peaks(vis)
    events_a, events_v = int((audio_on > 0).sum()), int((vis > 0).sum())
    if events_a < 4 or events_v < 4:
        return []
    max_lag = int(round(max_seconds * fps))
    lags = np.arange(-max_lag, max_lag + 1)
    scores = np.array([_corr_at(vis, audio_on, int(l)) for l in lags])
    best = int(np.argmax(scores))
    lag, peak = int(lags[best]), float(scores[best])
    others = scores[np.abs(lags - lag) > 2]
    second = float(others.max()) if others.size else 0.0
    zero = float(scores[max_lag])
    if abs(lag) < 2 or peak < 0.5 or peak - second < 0.2 or peak - zero < 0.25:
        return []
    conf = 0.40 + 0.30 * _score(peak, 0.5, 0.9) + 0.30 * _score(peak - second, 0.2, 0.6)
    evidence = {"lag_frames": lag, "offset_ms": round(lag / fps * 1000, 1), "peak_corr": round(peak, 3),
                "second_peak": round(second, 3), "zero_lag_corr": round(zero, 3), "audio_events": events_a,
                "visual_events": events_v}
    if min(events_a, events_v) < 6:
        conf = min(conf, 0.7)
        evidence["why_confirm"] = "few sync events"
    return [Finding("audio_offset", 0, sig.n, round(conf, 3), evidence, "audio_shift", 1, [],
                    {"offset_seconds": round(lag / fps, 4)})]


def _keep_peaks(x: np.ndarray) -> np.ndarray:
    positive = x[x > 0]
    if positive.size == 0:
        return np.zeros_like(x)
    thr = max(float(np.median(positive)) * 3.0, float(x.max()) * 0.25)
    out = np.zeros_like(x)
    for i in range(len(x)):
        if x[i] >= thr and x[i] == x[max(0, i - 2) : i + 3].max():
            out[i] = 1.0
    return out


def _corr_at(vis: np.ndarray, aud: np.ndarray, lag: int) -> float:
    """Dilated overlap of event trains; positive lag = audio arrives after picture."""
    if lag >= 0:
        v, a = vis[: len(vis) - lag], aud[lag:]
    else:
        v, a = vis[-lag:], aud[: len(aud) + lag]
    if v.sum() == 0 or a.sum() == 0:
        return 0.0
    dilated = np.convolve(a, [1, 1, 1], mode="same") > 0
    hit_v = float((v * dilated).sum() / v.sum())
    dilated_v = np.convolve(v, [1, 1, 1], mode="same") > 0
    hit_a = float((a * dilated_v).sum() / a.sum())
    return 2 * hit_v * hit_a / max(hit_v + hit_a, 1e-6)


def diagnose_frames(sig: Signals, audio: np.ndarray | None, sample_rate: int | None, fps: float,
                    known_cuts: list[int] | None = None) -> tuple[list[Finding], list[tuple[int, int]]]:
    bad, cuts = detect_bad_segments(sig, find_spikes(sig), find_structure_breaks(sig))
    if known_cuts:
        # A glitch is "content breaks, then returns". Across a real cut nothing can return:
        # such a candidate is a short real shot, or fast motion right after a cut.
        known = sorted(set(known_cuts))
        bad = [f for f in bad if not any(f.start <= k <= f.end for k in known)]
        cuts = sorted(set(cuts) | set(known))
    shots = shots_from_cuts(sig.n, cuts)
    blocked = _mask(sig.n, bad)
    # Frames next to a hard cut carry unreliable temporal evidence.
    for c in cuts:
        blocked[max(0, c - 1) : min(sig.n, c + 1)] = True
    luma = detect_luma_events(sig, shots, blocked)
    blocked_c = blocked | _mask(sig.n, luma, pad=2)
    color = detect_color_jumps(sig, shots, blocked_c)
    # Encoders often stall for several frames after garbage or strobing; do not call that a drop.
    recovery = blocked_c.copy()
    for f in bad + luma:
        recovery[f.end : min(sig.n, f.end + 10)] = True
    dropped = detect_dropped(sig, shots, recovery)
    sync_block = _mask(sig.n, bad + luma + dropped)
    offset = detect_audio_offset(sig, audio, sample_rate, fps, sync_block)
    findings = sorted(bad + luma + color + dropped + offset, key=lambda f: (f.start, f.defect))
    for number, finding in enumerate(findings, 1):
        finding.id = f"F{number:03d}"
    return findings, shots
