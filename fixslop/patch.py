"""Tracked clone patches from the same video. Emit masked edit candidates, never a delivery."""

from __future__ import annotations

import itertools
import json
import math
import subprocess
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .donor import _extent, _planes, _pose, exclusions, resolve
from .media import MediaError, probe
from .timeline import FFV1, _font, _fps_str, _grid, _labelled, _raw_frames, count_frames


def _number(x):
    return type(x) in (float, int) and math.isfinite(x)


def _edits(video, info, total, first, last):
    segments = [{"file": "patch.mkv", "mask": "mask.mkv", "frames": last - first + 1, "covers": [first, last]}]
    if first:
        segments.insert(0, {"src": [0, first - 1]})
    if last + 1 < total:
        segments.append({"src": [last + 1, total - 1]})
    return {
        "schema": "fixslop.edits/v1",
        "source": str(video),
        "output": "master.mkv",
        "delivery": "patched.mp4",
        "audio": "original" if info.has_audio else "none",
        "segments": segments,
    }


def _validate_exclusions(plan, w, h):
    if "exclude" in plan and not isinstance(plan["exclude"], list):
        raise ValueError("exclude must be a list of pixel rectangles")
    for rect in plan.get("exclude", []):
        if not isinstance(rect, list) or len(rect) != 4 or not all(map(_number, rect)):
            raise ValueError("expected [x,y,width,height] for exclude")
        x, y, bw, bh = rect
        if not (x >= 0 and y >= 0 and bw > 0 and bh > 0 and x + bw <= w and y + bh <= h):
            raise ValueError("exclude rectangle outside video")


def _validate(plan, count, w, h):
    if (
        not isinstance(plan, dict)
        or "tracks" not in plan
        or set(plan) - {"tracks", "exclude"}
        or not isinstance(plan["tracks"], list)
        or not plan["tracks"]
    ):
        raise ValueError("expected a nonempty tracks list")
    _validate_exclusions(plan, w, h)
    for t in plan["tracks"]:
        if not isinstance(t, dict) or set(t) - {
            "keys",
            "auto",
            "offset",
            "donor",
            "feather",
            "search",
            "min_score",
            "protect_above",
        }:
            raise ValueError("invalid track or unknown option")
        keys = t.get("keys")
        if not isinstance(keys, list) or not keys or len({"offset", "donor", "auto"} & t.keys()) != 1:
            raise ValueError("each track needs keys and exactly one of offset, donor or auto")
        if "auto" in t and t["auto"] is not True:
            raise ValueError("auto must be true")
        if "offset" in t:
            off = t["offset"]
            if not isinstance(off, list) or len(off) != 2 or not all(map(_number, off)) or not any(off):
                raise ValueError("expected nonzero [dx,dy]")
        for key in keys + ([t["donor"]] if "donor" in t else []):
            if not isinstance(key, list) or len(key) != 6 or not all(map(_number, key)):
                raise ValueError("expected [frame,cx,cy,width,height,degrees]")
            i, x, y, bw, bh, _ = key
            if not (
                type(i) is int and 0 <= i < count and 0 <= x < w and 0 <= y < h and 2 <= bw <= w and 2 <= bh <= h
            ):
                raise ValueError(f"invalid frame or box: {key}")
        if any(a[0] >= b[0] for a, b in itertools.pairwise(keys)):
            raise ValueError("key frames must increase strictly")
        for name, limit in [("search", 32), ("min_score", 1), ("feather", 1), ("protect_above", 255)]:
            val = t.get(name, 0)
            if not _number(val) or not 0 <= val <= limit or (name == "search" and type(val) is not int):
                raise ValueError(f"invalid {name}")


def _track(luma, pose, previous, track):
    """Search around predicted motion using the last explicit key as a fixed reference."""
    x, y, bw, bh, _ = pose
    h, w = luma.shape
    radius = track["search"]
    if previous is None:
        dx, dy = np.meshgrid(*[np.arange(-int(v / 2), int(v / 2), max(1, int(v / 20))) for v in (bw, bh)])
        ref = luma[np.clip(round(y) + dy, 0, h - 1), np.clip(round(x) + dx, 0, w - 1)].astype(float)
        ref -= ref.mean()
        if not np.linalg.norm(ref):
            raise ValueError("flat tracking reference; use manual keys")
        return (dx, dy, ref / np.linalg.norm(ref), np.zeros(2)), 1.0
    dx, dy, ref, delta = previous
    sx, sy = np.meshgrid(*([np.arange(-radius, radius + 1)] * 2))
    xx = round(x + delta[0]) + sx.ravel()
    yy = round(y + delta[1]) + sy.ravel()
    samples = luma[
        np.clip(yy[:, None] + dy.ravel(), 0, h - 1), np.clip(xx[:, None] + dx.ravel(), 0, w - 1)
    ].astype(float)
    samples -= samples.mean(axis=1, keepdims=True)
    scores = (samples * ref.ravel()).sum(axis=1) / np.maximum(np.linalg.norm(samples, axis=1), 1e-9)
    best = scores.argmax()
    score = float(scores[best])
    if score < track.get("min_score", 0.7):
        raise ValueError(f"tracking lost ({score:.3f}); add a key or disable search")
    new = np.array([xx[best], yy[best]])
    delta = new - pose[:2]
    pose[:2] = new
    return (dx, dy, ref, delta), score


def _sample(src, x, y):
    h, w = src.shape
    x, y = x.clip(0, w - 1), y.clip(0, h - 1)
    i, j = x.astype(int), y.astype(int)
    p, q = np.minimum(i + 1, w - 1), np.minimum(j + 1, h - 1)
    u, v = x - i, y - j
    return np.rint((1 - v) * ((1 - u) * src[j, i] + u * src[j, p]) + v * ((1 - u) * src[q, i] + u * src[q, p]))


def _paste(original, dest, mask, pose, donor, source, track):
    x, y, bw, bh, angle = pose
    tx, ty, tw, th, theta = source
    height, width = mask.shape
    for cx, cy, a, b, deg in (source, pose):
        r = math.radians(deg)
        rx, ry = math.hypot(a * math.cos(r), b * math.sin(r)) / 2, math.hypot(a * math.sin(r), b * math.cos(r)) / 2
        if cx - rx < 0 or cy - ry < 0 or cx + rx > width or cy + ry > height:
            raise ValueError("target or donor ellipse outside video")
    r, s = math.radians(angle), math.radians(theta)
    left, top = int((x - rx) / 2) * 2, int((y - ry) / 2) * 2
    right, bottom = math.ceil((x + rx) / 2) * 2, math.ceil((y + ry) / 2) * 2
    yy, xx = np.mgrid[top:bottom, left:right]
    u = ((xx + 0.5 - x) * math.cos(r) + (yy + 0.5 - y) * math.sin(r)) * 2 / bw
    v = ((yy + 0.5 - y) * math.cos(r) - (xx + 0.5 - x) * math.sin(r)) * 2 / bh
    alpha = np.clip((1 - np.hypot(u, v)) / max(track.get("feather", 0.25), 1e-9), 0, 1)
    if "protect_above" in track:
        lum = original[0][top:bottom, left:right].astype(float)
        alpha *= np.clip((track["protect_above"] - lum) / 12, 0, 1)
    m = np.rint(alpha * 255).astype(np.uint8)
    region = mask[top:bottom, left:right]
    if not m.any() or np.any(_blocks(region).any((1, 3)) & _blocks(m).any((1, 3))):
        raise ValueError("empty or overlapping patch masks")
    region |= m
    px = tx + (u * tw * math.cos(s) - v * th * math.sin(s)) / 2
    py = ty + (u * tw * math.sin(s) + v * th * math.cos(s)) / 2
    luma = m > 0
    chroma = _blocks(luma).any((1, 3))
    for k, (out, src) in enumerate(zip(dest, donor)):
        step = 2 if k else 1
        if k == 1:
            px, py = _blocks(px).mean((1, 3)), _blocks(py).mean((1, 3))
        active = chroma if k else luma
        view = out[top // step : bottom // step, left // step : right // step]
        view[active] = _sample(src, px[active] / step - 0.5, py[active] / step - 0.5)


def _blocks(a):
    return a.reshape(len(a) // 2, 2, -1, 2)


@contextmanager
def _writer(path, info, fmt):
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        fmt,
        "-s",
        f"{info.width}x{info.height}",
        "-r",
        _fps_str(info.fps),
        "-i",
        "-",
        *FFV1,
        str(path),
    ]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
        try:
            yield proc.stdin
            proc.stdin.close()
        except BrokenPipeError as exc:
            raise MediaError("patch encoder stopped") from exc
        if proc.wait():
            raise MediaError(f"cannot encode {path.name}")


def _tile(luma, mask, pose, label):
    """Luma detail with translucent red mask, for checking every tracked frame."""
    x, y, w, h, _ = pose
    r = math.ceil(max(w, h))
    crop = np.s_[max(0, round(y) - r) : round(y) + r, max(0, round(x) - r) : round(x) + r]
    image = Image.fromarray(luma[crop]).convert("RGB")
    image.paste((255, 60, 40), (0, 0, *image.size), Image.fromarray(mask[crop] // 2))
    image.thumbnail((168, 168))
    scale = 168 / max(image.size)
    return _labelled(image.resize(tuple(max(1, round(dim * scale)) for dim in image.size)), label, _font(14))


def _donor_tile(luma, box, track, rank):
    frame, x, y, w, h, _ = box
    radius = max(w, h) * 2
    left, top = max(0, x - radius), max(0, y - radius)
    crop = luma[top : y + radius, left : x + radius]
    tile = Image.fromarray(crop).convert("RGB")
    scale = 224 / max(tile.size)
    tile = tile.resize(tuple(max(1, round(v * scale)) for v in tile.size))
    cx, cy = x - left, y - top
    ImageDraw.Draw(tile).ellipse(
        tuple(v * scale for v in (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)), outline=(48, 245, 145), width=2
    )
    return _labelled(tile, f"track {track}  #{rank}   f{frame}", _font(15))


def _donors(video, tracks, ranking, w, h):
    wanted = {t["donor"][0] for t in tracks if "donor" in t}
    if not wanted:
        return {}, []
    previews = {}
    for row in ranking:
        for rank, choice in enumerate(row["choices"], 1):
            box = choice["donor"]
            previews.setdefault(box[0], []).append((row["track"], rank, box))
    donors, tiles = {}, {}
    indices = wanted | previews.keys()
    first, last = min(indices), max(indices)
    for i, raw in enumerate(_raw_frames(video, first, last - first + 1, w, h, "yuv420p"), first):
        if i not in indices:
            continue
        planes = _planes(raw, w, h)
        if i in wanted:
            donors[i] = planes
        for track, rank, box in previews.get(i, []):
            tiles[track, rank] = _donor_tile(planes[0], box, track, rank)
    if wanted != donors.keys() or len(tiles) != sum(map(len, previews.values())):
        raise MediaError("incomplete donor decode")
    return donors, [tiles[key] for key in sorted(tiles)]


def _guard(pose, blocked, reason="patch or source touches an excluded region"):
    x, y, rx, ry = _extent(pose)
    if any(abs(x - a) <= rx + bw + 2 and abs(y - b) <= ry + bh + 2 for a, b, bw, bh in blocked):
        raise ValueError(reason)


def patch(video, plan, out):
    video, out = Path(video).resolve(), Path(out)
    info = probe(video)
    w, h = info.width, info.height
    if info.pix_fmt != "yuv420p" or w % 2 or h % 2 or info.variable_frame_rate:
        raise ValueError("patch requires even-sized constant-rate yuv420p")
    total = count_frames(video)
    _validate(plan, total, w, h)
    if out.exists():
        raise ValueError("choose a new output directory")
    out.parent.mkdir(parents=True, exist_ok=True)
    plan, ranking = resolve(video, plan, w, h)
    tracks = plan["tracks"]
    blocked = exclusions(plan)
    # A second moving track can deviate from its interpolated box during search.
    # Recheck chosen sources against actual tracked positions on their source frame.
    auto_sources = {}
    for row in ranking:
        frame, *source = row["choices"][0]["donor"]
        auto_sources.setdefault(frame, []).append(_extent(source))
    donors, donor_tiles = _donors(video, tracks, ranking, w, h)
    states, log = {}, []
    first = min(t["keys"][0][0] for t in tracks)
    last = max(t["keys"][-1][0] for t in tracks)
    n = last - first + 1
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        root = Path(tmp)
        tiles, page = [], 1
        with (
            _writer(root / "patch.mkv", info, "yuv420p") as pix,
            _writer(root / "mask.mkv", info, "gray") as masks,
            closing(_raw_frames(video, first, n, w, h, "yuv420p")) as frames,
        ):
            for i, raw in enumerate(frames, first):
                result, mask = raw.copy(), np.zeros((h, w), np.uint8)
                orig, dest = _planes(raw, w, h), _planes(result, w, h)
                hits = []
                for j, t in enumerate(tracks):
                    keys = t["keys"]
                    if not keys[0][0] <= i <= keys[-1][0]:
                        continue
                    pose, score = _pose(keys, i), None
                    try:
                        if t.get("search"):
                            prev = None if any(k[0] == i for k in keys) else states[j]
                            states[j], score = _track(orig[0], pose, prev, t)
                        if "donor" in t:
                            f, *box = t["donor"]
                            donor = donors[f]
                        else:
                            donor, box = orig, pose.copy()
                            box[:2] += t["offset"]
                        if i in auto_sources:
                            _guard(pose, auto_sources[i], "automatic source overlaps tracked defect; add a key")
                        if blocked:
                            _guard(pose, blocked)
                            _guard(box, blocked)
                        _paste(orig, dest, mask, pose, donor, box, t)
                    except ValueError as exc:
                        raise ValueError(f"frame {i}, track {j}: {exc}") from exc
                    hits.append({"track": j, "pose": pose.tolist(), "score": score})
                if not hits:
                    raise ValueError("disjoint ranges: use separate plans for each continuous span")
                for hit in hits:
                    tiles.append(_tile(orig[0], mask, hit["pose"], f"f{i}  track {hit['track']}"))
                    if len(tiles) == 30:
                        _grid(tiles, 6).save(root / f"mask_{page:03}.jpg", quality=90)
                        tiles.clear()
                        page += 1
                pix.write(result.tobytes())
                masks.write(mask.tobytes())
                log.append({"frame": i, "pixels": int(np.count_nonzero(mask)), "hits": hits})
        if tiles:
            _grid(tiles, min(len(tiles), 6)).save(root / f"mask_{page:03}.jpg", quality=90)
        if len(log) != n:
            raise MediaError("incomplete decode")
        edits = _edits(video, info, total, first, last)
        if ranking:
            _grid(donor_tiles, min(3, len(donor_tiles))).save(root / "donors.jpg", quality=92)
            (root / "donors.json").write_text(json.dumps(ranking, indent=2) + "\n", encoding="utf-8")
            (root / "resolved.json").write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        for name, data in [("edits", edits), ("tracking", {"plan": plan, "frames": log})]:
            (root / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        root.rename(out)
    return edits
