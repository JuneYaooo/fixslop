"""Expand sparse patch or warp keys against original frames, without editing the video."""

from __future__ import annotations

import itertools
import json
import tempfile
from collections import defaultdict
from contextlib import closing
from copy import deepcopy
from functools import partial
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from . import motion, patch, recovery, warp
from .donor import _extent, _pose, exclusions
from .media import MediaError, probe, sha256_file
from .timeline import (
    SCAN_SCHEMA,
    _font,
    _grid,
    _labelled,
    _raw_frames,
    count_frames,
    hidden_cuts,
    scan_signals,
)


def _spans(items, only, span):
    if only is not None and (type(only) is not int or not 0 <= only < len(items)):
        raise ValueError("invalid layer or track index")
    for index, item in enumerate(items):
        if only is not None and only != index:
            continue
        keys = item["keys"]
        if span and not (span[0] in {k[0] for k in keys} and span[1] in {k[0] for k in keys}):
            raise ValueError(f"item {index}: range must start and end on existing keys")
        for a, b in itertools.pairwise(keys):
            if b[0] - a[0] > 1 and (not span or (span[0] <= a[0] and b[0] <= span[1])):
                yield index, [a, b]


def _boundaries(video, total, scan):
    """Static backgrounds can hide a real edit from the ordinary cut detector."""
    if scan is None:
        signals = scan_signals(video)
        if len(signals["thumbs"]) != total:
            raise MediaError("shot detection and source frame counts disagree")
        cuts = signals["cuts"]
        return sorted(set(cuts + hidden_cuts(signals["thumbs"], cuts)))
    data = json.loads(Path(scan).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != SCAN_SCHEMA:
        raise ValueError("expected a scan.json report")
    source = data.get("input")
    if not isinstance(source, dict) or source.get("frames") != total or source.get("sha256") != sha256_file(video):
        raise ValueError("scan does not match this video")
    shots, possible = data.get("shots"), data.get("possible_missed_cuts", [])
    if not isinstance(shots, list) or not shots or not isinstance(possible, list):
        raise ValueError("invalid shot list in scan")
    cuts = []
    start = 0
    for shot in shots:
        end = shot.get("end_frame") if isinstance(shot, dict) else None
        if type(end) is not int or shot.get("start_frame") != start or not start <= end < total:
            raise ValueError("invalid shot range in scan")
        if start:
            cuts.append(start)
        start = end + 1
    if start != total or any(type(c) is not int or not 0 < c < total for c in possible):
        raise ValueError("invalid frame coverage in scan")
    return sorted(set(cuts + possible))


def _read(video, start, stop, w, h):
    with closing(_raw_frames(video, start, stop - start + 1, w, h, "gray")) as raw:
        for i in range(start, stop + 1):
            frame = next(raw, None)
            if frame is None:
                raise MediaError(f"incomplete decode at frame {i}")
            yield i, frame.reshape(h, w)


def _choose_mesh(guides, pairs, w, h, plan, radius, *, start=0):
    paths, losses, records = motion.mesh_paths(guides, pairs)
    viable = {}
    rejected = {}
    for name, trial in paths.items():
        # Anchor coordinates are authoritative even at floating point boundaries.
        trial[[0, -1]] = guides[[0, -1]]
        try:
            if np.max(abs(trial - guides)) > radius:
                raise ValueError("displacement exceeds radius")
            for grid in trial:
                warp._check_grid(grid, w, h, plan.get("exclude", []))
        except ValueError as exc:
            rejected[name] = str(exc)
            continue
        viable[name] = float(np.mean(losses[name]))
    if not viable:
        raise ValueError(f"no valid mesh: {rejected}")
    best = min(viable, key=viable.get)
    # A legal grid is not proof of tracking. If both observed motions disagree
    # with the guide and both were rejected, do not silently invent a straight path.
    if set(viable) == {"linear"}:
        alternative = min(rejected, key=lambda k: np.mean(losses[k]))
        if motion.improves(losses["linear"], losses[alternative]):
            shift = abs(paths[alternative] - guides).max(axis=(1, 2, 3))
            pos = int(shift[1:-1].argmax()) + 1
            raise ValueError(
                f"unsupported linear fallback; add a mesh key near frame {start + pos} "
                f"(estimated deviation {shift[pos]:.1f}px, rejected: {rejected})"
            )
    # Prefer the simpler fit when the advantage is within one paired standard error.
    for name in viable:
        if not motion.improves(losses[name], losses[best]):
            best = name
            break
    for rec, loss in zip(records, losses[best]):
        rec["motion_error_px"] = loss
    return paths[best], records, {"method": best, "validation_error_px": viable, "rejected": rejected}


def _safe_pose(pose, item, blocked, w, h):
    for offset in [None, item["offset"]] if "offset" in item else [None]:
        box = pose.copy()
        if offset:
            box[:2] += offset
        x, y, rx, ry = _extent(box)
        if x < rx or x + rx > w or y < ry or y + ry > h:
            raise ValueError("tracked region outside video")
        patch._guard(box, blocked)


def _review_frame(steps, mesh):
    """Return an inferred frame on the weaker side of the worst transition, never an anchor."""

    def error(step):
        if mesh:
            return step["motion_error_px"]
        return step["anchor_error"] + step["step_error"] + 0.60 * step["relative_jump"] ** 2

    worst = max(steps, key=error)
    return min(worst["frame"], steps[-1]["frame"] - 1)


def _solve(video, plan, mesh, items, jobs, w, h, radius):
    """One streaming pass. Retain only cropped templates or sparse point matches for active spans."""
    start = min(keys[0][0] for _, keys in jobs)
    stop = max(keys[1][0] for _, keys in jobs)
    pending = defaultdict(list)
    for j, keys in jobs:
        pending[keys[0][0]].append((j, keys, []))
    reports = []
    blocked = exclusions(plan)
    active = []
    prev = None
    for i, image in _read(video, start, stop, w, h):
        active.extend(pending.pop(i, []))
        for j, keys, observations in active:
            a, b = keys[0][0], keys[1][0]
            try:
                if mesh:
                    if i == a:
                        continue
                    before = warp._at(keys, i - 1)[0]
                    hint = (warp._at(keys, i)[0] - before).mean((0, 1))
                    observations.append(motion.correspondences(prev, image, before, hint, min(radius, 24)))
                else:
                    pose = _pose(keys, i)
                    observations.append(motion.patch_window(image, pose, radius))
                if i != b:
                    continue
                frames = range(a, b + 1)
                if mesh:
                    guide = np.stack([warp._at(keys, f)[0] for f in frames])
                    path, steps, meta = _choose_mesh(guide, observations, w, h, plan, radius, start=a)
                else:
                    guide = np.stack([_pose(keys, f) for f in frames])
                    guard = partial(_safe_pose, item=items[j], blocked=blocked, w=w, h=h)
                    path, steps, decision = recovery.recover(guide, observations, radius, a, guard)
                    meta = {"method": "templates", "recovery": decision}
                for pos, f in enumerate(frames):
                    if pos:
                        steps[pos - 1]["frame"] = f
                    if f in (a, b):
                        continue
                    if mesh:
                        key = [f, path[pos].tolist(), float(warp._at(keys, f)[1])]
                    else:
                        key = [f, *path[pos].tolist()]
                    items[j]["keys"].append(key)
                reports.append(
                    {
                        "item": j,
                        "range": [a, b],
                        **meta,
                        "review_frame": _review_frame(steps, mesh),
                        "steps": steps,
                    }
                )
            except ValueError as exc:
                raise ValueError(f"item {j}, span {a}-{b}, reading f{i}: {exc}") from exc
        active = [job for job in active if job[1][-1][0] > i]
        prev = image
    for item in items:
        item["keys"].sort(key=lambda k: k[0])
    return sorted(reports, key=lambda r: (r["item"], r["range"]))


def _tile(im, points, baseline, frame, label):
    coords = np.vstack([points.reshape(-1, 2), baseline.reshape(-1, 2)])
    left, top = np.maximum(0, np.floor(coords.min(0) - 16)).astype(int)
    right, bottom = np.ceil(coords.max(0) + 16).astype(int)
    size = 240
    crop = Image.fromarray(im[top:bottom, left:right]).convert("RGB")
    scale = size / max(crop.size)
    crop = crop.resize(tuple(max(1, round(x * scale)) for x in crop.size))
    tile = Image.new("RGB", (size, size))
    offset = np.array([(size - d) // 2 for d in crop.size])
    tile.paste(crop, tuple(offset))
    draw = ImageDraw.Draw(tile)
    for shape, color in ((baseline, (253, 181, 62)), (points, (64, 251, 156))):
        grid = (shape - [left, top]) * scale + offset
        for line in [*grid, *grid.transpose(1, 0, 2)]:
            if len(line) > 1:
                draw.line([tuple(p) for p in line], fill=color, width=1)
    return _labelled(tile, f"{label}   f{frame}", _font(14))


def _outline(key, mesh):
    if mesh:
        return np.array(key, float)
    x, y, w, h, a = key
    t = np.linspace(0, 2 * np.pi, 49)
    c, s = np.cos(np.deg2rad(a)), np.sin(np.deg2rad(a))
    uv = np.stack([np.cos(t) * w / 2, np.sin(t) * h / 2], axis=1)
    return (uv @ np.array([[c, s], [-s, c]]) + [x, y])[None]


def _sheets(video, root, reports, original, items, mesh, w, h):
    by_frame = defaultdict(list)
    retries = defaultdict(dict)
    review = {(r["item"], r["review_frame"]) for r in reports}
    for r in reports:
        a, b = r["range"]
        for i in range(a + 1, b):
            by_frame[i].append(r["item"])
        decision = r.get("recovery", {})
        if decision.get("flagged"):
            frames = set(decision["flagged"])
            if decision["peak_frame"] is not None:
                frames.add(decision["peak_frame"])
            for f in frames:
                for i in range(f - 1, min(b, f + 1) + 1):
                    retries[i][r["item"]] = r["steps"][i - a - 1]["original_center"] if i > a else None
    lookup = [{k[0]: k for k in t["keys"]} for t in items]
    pages = defaultdict(int)
    sheets = defaultdict(list)

    def flush(name):
        tiles = sheets[name]
        if tiles:
            pages[name] += 1
            _grid(tiles, min(len(tiles), 5)).save(root / f"{name}_{pages[name]:03}.jpg", quality=91)
            tiles.clear()

    def add(name, tile):
        sheets[name].append(tile)
        if len(sheets[name]) == 20:
            flush(name)

    frames = by_frame.keys() | retries.keys()
    for i, im in _read(video, min(frames), max(frames), w, h):
        for j in by_frame.get(i, []):
            keys = original[j]["keys"]
            key = lookup[j][i]
            actual = key[1] if mesh else key[1:]
            linear = warp._at(keys, i)[0] if mesh else _pose(keys, i)
            tag = f"#{j}  REVIEW" if (j, i) in review else f"#{j}"
            add("paths", _tile(im, _outline(actual, mesh), _outline(linear, mesh), i, tag))
        for j, center in retries.get(i, {}).items():
            actual = lookup[j][i][1:]
            prior = [*center, *actual[2:]] if center is not None else actual
            add("recovery", _tile(im, _outline(actual, False), _outline(prior, False), i, f"#{j}  RECHECK"))
    for name in sheets:
        flush(name)


def follow(video, plan, out, *, only=None, span=None, radius=48, scan=None):
    video, out = Path(video).resolve(), Path(out)
    if out.exists():
        raise ValueError("choose a new output directory")
    if type(radius) is not int or not 1 <= radius <= 96:
        raise ValueError("radius must be an integer between 1 and 96")
    if span is not None and (
        not isinstance(span, (tuple, list))
        or len(span) != 2
        or not all(type(v) is int for v in span)
        or not 0 <= span[0] < span[1]
    ):
        raise ValueError("expected an increasing start-end frame range")
    info = probe(video)
    w, h = info.width, info.height
    if info.pix_fmt != "yuv420p" or w % 2 or h % 2 or info.variable_frame_rate:
        raise ValueError("follow requires even-sized constant-rate yuv420p")
    total = count_frames(video)
    mesh = isinstance(plan, dict) and "layers" in plan
    field = "layers" if mesh else "tracks"
    validate = warp._validate if mesh else patch._validate
    validate(plan, total, w, h)
    resolved = deepcopy(plan)
    items = resolved[field]
    jobs = list(_spans(items, only, span))
    if not jobs:
        raise ValueError("no gaps to follow between the requested keys")
    for j, _ in jobs:
        if items[j].get("search"):
            raise ValueError("remove patch search before following sparse keys")
    cuts = _boundaries(video, total, scan)
    for j, (a, b) in jobs:
        for cut in cuts:
            if a[0] < cut <= b[0]:
                raise ValueError(
                    f"item {j}, span {a[0]}-{b[0]} crosses a possible cut at frame {cut}; "
                    "check the transition and split the span"
                )
    reports = _solve(video, plan, mesh, items, jobs, w, h, radius)
    validate(resolved, total, w, h)
    meta = {
        "command": "warp" if mesh else "patch",
        "radius": radius,
        "cut_boundaries": cuts,
        "spans": reports,
        "filled": sum(r["range"][1] - r["range"][0] - 1 for r in reports),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        root = Path(tmp)
        _sheets(video, root, reports, plan[field], items, mesh, w, h)
        for name, data in [("resolved", resolved), ("motion", meta)]:
            (root / f"{name}.json").write_text(
                json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8"
            )
        root.rename(out)
    return meta
