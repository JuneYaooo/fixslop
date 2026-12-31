"""Piecewise affine, keyframed transfers within one video, entirely in its original YUV planes."""

from __future__ import annotations

import json
import tempfile
from contextlib import closing
from pathlib import Path

import numpy as np
from PIL import Image

from .donor import _planes, _pose
from .media import MediaError, probe
from .patch import _blocks, _edits, _number, _sample, _validate_exclusions, _writer
from .timeline import _font, _grid, _labelled, _raw_frames, count_frames


def _cross(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def _bounds(grid):
    # Round out to full 4:2:0 blocks, including for the exclusion check.
    lo = np.floor(grid.min(axis=(0, 1)) / 2).astype(int) * 2
    hi = np.ceil(grid.max(axis=(0, 1)) / 2).astype(int) * 2
    return (*lo, *hi)


def _check_grid(grid, w, h, exclude):
    if (grid < 0).any() or (grid > [w, h]).any():
        raise ValueError("grid outside video")
    a, b, c, d = grid[:-1, :-1], grid[:-1, 1:], grid[1:, 1:], grid[1:, :-1]
    if (_cross(b - a, c - a) <= 1e-6).any() or (_cross(c - a, d - a) <= 1e-6).any():
        raise ValueError("folded or collapsed triangle")
    # Positive triangles are only locally sufficient. The perimeter must also be simple.
    edge = np.concatenate((grid[0, :-1], grid[:-1, -1], grid[-1, :0:-1], grid[:0:-1, 0]))
    end = np.roll(edge, -1, axis=0)
    lo, hi = np.minimum(edge, end), np.maximum(edge, end)
    for i, (p, q) in enumerate(zip(edge, end)):
        stop = len(edge) if i else len(edge) - 1
        others = slice(i + 2, stop)
        hits = ((lo[i] <= hi[others]) & (lo[others] <= hi[i])).all(axis=1)
        if hits.any():
            u, v = edge[others][hits], end[others][hits]
            if (
                (_cross(q - p, u - p) * _cross(q - p, v - p) <= 0)
                & (_cross(v - u, p - u) * _cross(v - u, q - u) <= 0)
            ).any():
                raise ValueError("self-intersecting grid boundary")
    x0, y0, x1, y1 = _bounds(grid)
    for x, y, bw, bh in exclude:
        if x0 < x + bw and x1 > x and y0 < y + bh and y1 > y:
            raise ValueError("grid bounds touch an excluded region")


def _parse_grid(data):
    try:
        grid = np.asarray(data)
    except (TypeError, ValueError) as exc:
        raise ValueError("expected a rectangular grid") from exc
    if (
        grid.ndim != 3
        or min(grid.shape[:2]) < 2
        or grid.shape[2] != 2
        or grid.dtype.kind not in "fiu"
        or not np.isfinite(grid).all()
    ):
        raise ValueError("expected at least 2x2 finite [x,y] points")
    return grid.astype(float)


def _validate(plan, total, w, h):
    if (
        not isinstance(plan, dict)
        or set(plan) - {"layers", "exclude"}
        or not isinstance(plan.get("layers"), list)
        or not plan["layers"]
    ):
        raise ValueError("expected a nonempty layers list and optional exclude")
    _validate_exclusions(plan, w, h)
    exclude = plan.get("exclude", [])
    for layer in plan["layers"]:
        if not isinstance(layer, dict) or set(layer) - {"frame", "source", "keys", "feather", "restore", "supersample"}:
            raise ValueError("invalid layer or unknown option")
        samples = layer.get("supersample", 1)
        if type(samples) is not int or samples not in (1, 2, 4, 8):
            raise ValueError("supersample must be 1, 2, 4 or 8 samples per axis")
        if "frame" in layer and (type(layer["frame"]) is not int or not 0 <= layer["frame"] < total):
            raise ValueError("invalid source frame")
        if "restore" in layer:
            if samples != 1:
                raise ValueError("restore must sample the original pixel without supersampling")
            if layer["restore"] is not True or "frame" in layer or "source" in layer:
                raise ValueError("restore requires true and cannot take a source or frame")
            shape = None
        else:
            source = _parse_grid(layer.get("source"))
            _check_grid(source, w, h, exclude)
            shape = source.shape
        feather = layer.get("feather", [0] * 4)
        if not isinstance(feather, list) or len(feather) != 4 or not all(_number(f) and f >= 0 for f in feather):
            raise ValueError("feather needs four nonnegative widths in grid cells")
        if not isinstance(layer.get("keys"), list) or not layer["keys"]:
            raise ValueError("layer needs [frame,grid] keys")
        prev = -1
        for key in layer["keys"]:
            if (
                not isinstance(key, list)
                or len(key) not in (2, 3)
                or type(key[0]) is not int
                or not prev < key[0] < total
            ):
                raise ValueError("expected increasing [frame,grid] keys in range")
            if len(key) == 3 and (not _number(key[2]) or not 0 <= key[2] <= 1):
                raise ValueError("expected opacity between 0 and 1")
            target = _parse_grid(key[1])
            if shape is None:
                shape = target.shape
            if target.shape != shape:
                raise ValueError("source and target grids need the same shape")
            _check_grid(target, w, h, exclude)
            prev = key[0]


def _raster(source, target, feather, bounds, dx=0.5, dy=0.5):
    """Inverse barycentric map. Shared edges sample the same source and blend only once."""
    x0, y0, x1, y1 = bounds
    fields = np.zeros((3, y1 - y0, x1 - x0), np.float32)
    rows, cols = target.shape[:2]
    for j in range(rows - 1):
        for i in range(cols - 1):
            for mid in [(j, i + 1), (j + 1, i)]:
                corners = ([j, mid[0], j + 1], [i, mid[1], i + 1])
                a, b, c = target[corners]
                p, q, r = source[corners]
                left, top = np.floor(np.minimum(np.minimum(a, b), c)).astype(int)
                right, bottom = np.ceil(np.maximum(np.maximum(a, b), c)).astype(int)
                yy, xx = np.ogrid[top:bottom, left:right]
                x, y = xx + dx - a[0], yy + dy - a[1]
                bx, by = b - a
                cx, cy = c - a
                area = bx * cy - by * cx
                u, v = (x * cy - y * cx) / area, (y * bx - x * by) / area
                hit = (u >= -1e-8) & (v >= -1e-8) & (u + v <= 1 + 1e-8)
                u, v = u[hit], v[hit]
                sx, sy, alpha = fields[:, top - y0 : bottom - y0, left - x0 : right - x0]
                sx[hit] = p[0] + u * (q[0] - p[0]) + v * (r[0] - p[0])
                sy[hit] = p[1] + u * (q[1] - p[1]) + v * (r[1] - p[1])
                gx, gy = i + v + u * (mid[1] - i), j + v + u * (mid[0] - j)
                weight = np.ones_like(u)
                for width, dist in zip(feather, (gx, gy, cols - 1 - gx, rows - 1 - gy)):
                    if width:
                        weight = np.minimum(weight, dist / width)
                weight = weight.clip(0, 1)
                alpha[hit] = weight**2 * (3 - 2 * weight)
    return fields


def _at(keys, frame):
    target = _pose([key[:2] for key in keys], frame)[0]
    opacity = _pose([[k[0], k[2] if len(k) == 3 else 1] for k in keys], frame)[0]
    return target, opacity


def _minify(dest, donor, mask, source, target, feather, bounds, opacity, samples):
    """Integrate the warped donor over each output pixel, including partial edge coverage.
    One subpixel grid at a time keeps memory proportional to the patch area at every quality."""
    x0, y0, x1, y1 = bounds
    coverage = np.zeros((y1 - y0, x1 - x0), np.float32)
    colors = np.zeros((3, *coverage.shape), np.float32)
    offsets = (np.arange(samples) + 0.5) / samples
    for dy in offsets:
        for dx in offsets:
            sx, sy, weight = _raster(source, target, feather, bounds, dx, dy)
            hit = weight > 0
            coverage += weight
            for plane, src, step in zip(colors, donor, (1, 2, 2)):
                plane[hit] += weight[hit] * _sample(src, sx[hit] / step - 0.5, sy[hit] / step - 0.5)
    if not coverage.any():
        raise ValueError("empty warp mask")
    scale = opacity / (samples * samples)
    coverage *= scale
    mask[y0:y1, x0:x1][coverage > 0] = 255
    for plane, out, step in zip(colors, dest, (1, 2, 2)):
        # Average premultiplied chroma across the four luma pixels sharing this sample.
        alpha = coverage if step == 1 else _blocks(coverage).mean((1, 3))
        value = plane if step == 1 else _blocks(plane).mean((1, 3))
        view = out[y0 // step : y1 // step, x0 // step : x1 // step]
        view[:] = np.rint(view * (1 - alpha) + value * scale).clip(0, 255)


def _apply(dest, donor, mask, layer, target, opacity):
    bounds = _bounds(target)
    x0, y0, x1, y1 = bounds
    source = np.asarray(layer.get("source", target), float)
    feather = layer.get("feather", [])
    samples = layer.get("supersample", 1)
    if samples > 1:
        return _minify(dest, donor, mask, source, target, feather, bounds, opacity, samples)
    sx, sy, a = _raster(source, target, feather, bounds)
    if not a.any():
        raise ValueError("empty warp mask")
    a *= opacity
    # Composite the ordered layers here. render needs only the binary union, never a second feather.
    if layer.get("restore"):
        mask[y0:y1, x0:x1][a == 1] = 0
    else:
        mask[y0:y1, x0:x1][a > 0] = 255
    for k, (out, src) in enumerate(zip(dest, donor)):
        step = 2 if k else 1
        if k == 1:
            # Average only covered samples, otherwise boundary chroma would pull from (0,0).
            weights = _blocks(a).sum((1, 3))
            denom = np.where(weights > 0, weights, 1)
            sx, sy = (_blocks(field * a).sum((1, 3)) / denom for field in (sx, sy))
            a = weights / 4
        view = out[y0 // step : y1 // step, x0 // step : x1 // step]
        hit = a > 0
        values = _sample(src, sx[hit] / step - 0.5, sy[hit] / step - 0.5)
        view[hit] = np.rint(view[hit] * (1 - a[hit]) + values * a[hit])


def _tile(im, size, label):
    """Small masks need magnification too. Use the same scale across each seam row."""
    w, h = size
    scale = min(w / im.width, h / im.height)
    resized = tuple(max(1, round(dim * scale)) for dim in im.size)
    im = im.resize(resized, Image.Resampling.NEAREST if scale > 1 else Image.Resampling.LANCZOS)
    tile = Image.new("RGB", size)
    tile.paste(im, ((w - im.width) // 2, (h - im.height) // 2))
    return _labelled(tile, label, _font(14))


def _preview(luma, mask, frame):
    x0, y0, x1, y1 = Image.fromarray(mask).getbbox()
    crop = (max(0, x0 - 16), max(0, y0 - 16), min(luma.shape[1], x1 + 16), min(luma.shape[0], y1 + 16))
    im = Image.fromarray(luma).crop(crop).convert("RGB")
    im.paste((255, 60, 48), mask=Image.fromarray(mask // 3).crop(crop))
    return _tile(im, (240, 220), f"f{frame}")


def _seam(prev, curr, i, scores, worst):
    """Compare adjacent frames on identical support. Rank for human review only."""
    if prev is None:
        return
    original, candidate, mask = prev
    src, dst, active = curr
    region = (mask | active) != 0
    before = np.abs(src[region].astype(np.int16) - original[region]).mean()
    after = np.abs(dst[region].astype(np.int16) - candidate[region]).mean()
    delta = float(after - before)
    scores.append(
        {
            "pair": [i - 1, i],
            "pixels": int(region.sum()),
            "source_mae": float(before),
            "candidate_mae": float(after),
            "delta": delta,
        }
    )
    if len(worst) == 5 and delta <= worst[-1][0]:
        return
    x0, y0, x1, y1 = Image.fromarray(region).getbbox()
    box = (max(0, x0 - 12), max(0, y0 - 12), min(region.shape[1], x1 + 12), min(region.shape[0], y1 + 12))
    tiles = []
    for label, frame, data in (
        ("Source", i - 1, original),
        ("Source", i, src),
        ("Warp", i - 1, candidate),
        ("Warp", i, dst),
    ):
        im = Image.fromarray(data).crop(box)
        tiles.append(_tile(im, (234, 182), f"{label}  f{frame}"))
    worst.append((delta, _grid(tiles, 4)))
    worst.sort(key=lambda item: -item[0])
    del worst[5:]


def warp(video, plan, out):
    video, out = Path(video).resolve(), Path(out)
    info = probe(video)
    w, h = info.width, info.height
    if info.pix_fmt != "yuv420p" or w % 2 or h % 2 or info.variable_frame_rate:
        raise ValueError("warp requires even-sized constant-rate yuv420p")
    if out.exists():
        raise ValueError("choose a new output directory")
    total = count_frames(video)
    _validate(plan, total, w, h)
    layers = plan["layers"]
    first = min(t["keys"][0][0] for t in layers)
    last = max(t["keys"][-1][0] for t in layers)
    n = last - first + 1
    donors = {}
    for f in sorted({t["frame"] for t in layers if "frame" in t}):
        with closing(_raw_frames(video, f, 1, w, h, "yuv420p")) as frames:
            raw = next(frames, None)
            if raw is None:
                raise MediaError(f"cannot read source frame {f}")
            donors[f] = _planes(raw, w, h)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        root = Path(tmp)
        log, tiles, page = [], [], 1
        start, stop = max(0, first - 1), min(total, last + 2)
        previous, scores, worst = None, [], []
        with (
            _writer(root / "patch.mkv", info, "yuv420p") as pix,
            _writer(root / "mask.mkv", info, "gray") as masks,
            closing(_raw_frames(video, start, stop - start, w, h, "yuv420p")) as frames,
        ):
            for i, raw in enumerate(frames, start):
                result, mask = raw.copy(), np.zeros((h, w), np.uint8)
                orig, dest = _planes(raw, w, h), _planes(result, w, h)
                if i < first or i > last:
                    current = (orig[0], orig[0], mask)
                    _seam(previous, current, i, scores, worst)
                    previous = current
                    continue
                active = []
                for j, layer in enumerate(layers):
                    keys = layer["keys"]
                    if not keys[0][0] <= i <= keys[-1][0]:
                        continue
                    target, opacity = _at(keys, i)
                    try:
                        _check_grid(target, w, h, plan.get("exclude", []))
                        _apply(dest, donors.get(layer.get("frame"), orig), mask, layer, target, opacity)
                    except ValueError as exc:
                        raise ValueError(f"frame {i}, layer {j}: {exc}") from exc
                    active.append(j)
                if not mask.any():
                    raise ValueError("disjoint ranges: use separate plans for each continuous span")
                current = (orig[0], dest[0], mask)
                _seam(previous, current, i, scores, worst)
                previous = current
                pix.write(result.tobytes())
                masks.write(mask.tobytes())
                log.append({"frame": i, "pixels": int(np.count_nonzero(mask)), "layers": active})
                tiles.append(_preview(orig[0], mask, i))
                if len(tiles) == 20 or i == last:
                    _grid(tiles, min(5, len(tiles))).save(root / f"mask_{page:03}.jpg", quality=90)
                    tiles.clear()
                    page += 1
        if len(log) != n or len(scores) != stop - start - 1:
            raise MediaError("incomplete decode")
        if worst:
            _grid([tile for _, tile in worst], 1).save(root / "seams.jpg", quality=92)
        scores.sort(key=lambda item: -item["delta"])
        (root / "seams.json").write_text(json.dumps(scores, indent=2) + "\n", encoding="utf-8")
        edits = _edits(video, info, total, first, last)
        for name, data in [("edits", edits), ("tracking", {"plan": plan, "frames": log})]:
            (root / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        root.rename(out)
    return edits
