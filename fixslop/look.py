"""Machine eyes for the agent: on-screen text, captions crossing cuts, and zoomed galleries of
detected hands and faces. Two backends give the same output: Apple Vision through a tiny Swift helper
(macOS, nothing downloaded) and portable open models (`fixslop[look]`, any OS; see portable_look.py).
Detections are candidates for the agent to look at, never verdicts."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import platform
import sys
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .media import MediaError, probe
from .timeline import _crop_expr, _font, _grid, _labelled, _sec, fit_tile_width, image_cost, count_frames, extract_frames, scan_signals

LOOK_SCHEMA = "fixslop.look/v1"
HELPER_SRC = Path(__file__).parent / "native" / "vision_look.swift"
BACKENDS = ("auto", "vision", "portable")
DEFAULT_LANGUAGES = "zh-Hans,en-US"


def vision_helper() -> Path:
    """Compile the Swift helper once into ~/.cache/fixslop and return its path."""
    if platform.system() != "Darwin":
        raise MediaError("the Vision backend needs macOS; use --backend portable (pip install 'fixslop[look]')")
    if not shutil.which("swiftc"):
        raise MediaError("the Vision backend needs the Swift compiler: run `xcode-select --install`, "
                         "or use --backend portable (pip install 'fixslop[look]')")
    digest = hashlib.sha256(HELPER_SRC.read_bytes()).hexdigest()[:10]
    exe = Path.home() / ".cache" / "fixslop" / f"vision_look-{digest}"
    if not exe.exists():
        exe.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(["swiftc", "-O", str(HELPER_SRC), "-o", str(exe)], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise MediaError(f"could not build the Vision helper: {proc.stderr.strip()[-400:]}")
    return exe


def resolve_backend(backend: str | None = None) -> str:
    """`vision` or `portable`. An explicit choice wins, then FIXSLOP_LOOK_BACKEND, then auto: Vision on macOS
    when the Swift helper builds, else the portable models."""
    choice = (backend or os.environ.get("FIXSLOP_LOOK_BACKEND") or "auto").strip().lower()
    if choice not in BACKENDS:
        raise ValueError(f"unknown look backend {choice!r}; use one of {', '.join(BACKENDS)}")
    if choice != "auto":
        return choice
    if platform.system() == "Darwin" and shutil.which("swiftc"):
        try:
            vision_helper()
            return "vision"
        except MediaError:
            pass
    return "portable"


def run_vision(images: list[Path], languages: str = DEFAULT_LANGUAGES) -> list[dict]:
    exe = vision_helper()
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write("\n".join(str(p) for p in images))
        listing = f.name
    try:
        proc = subprocess.run([str(exe), listing, languages], capture_output=True, text=True, encoding="utf-8")
    finally:
        Path(listing).unlink(missing_ok=True)
    if proc.returncode != 0:
        raise MediaError(f"Vision helper failed: {proc.stderr.strip()[-400:]}")
    return _clip_boxes([json.loads(line) for line in proc.stdout.splitlines() if line.strip()])


def detect(images: list[Path], languages: str = DEFAULT_LANGUAGES, backend: str = "auto") -> list[dict]:
    """One result per input in order. Keep failed requests distinct from empty detections."""
    if resolve_backend(backend) == "vision":
        results = run_vision(images, languages)
    else:
        from .portable_look import run_portable
        results = _clip_boxes(run_portable(images))
    by_path = {}
    for row in results:
        path = row.get("image")
        if path in by_path:
            by_path[path] = {"image": path, "error": "duplicate detection result"}
        elif not row.get("error") and not all(isinstance(row.get(k), list) for k in ("text", "hands", "faces")):
            by_path[path] = {"image": path, "error": "incomplete detection result"}
        else:
            by_path[path] = row
    return [by_path.get(str(p), {"image": str(p), "error": "missing detection result"}) for p in images]


def _clip_boxes(results: list[dict]) -> list[dict]:
    for r in results:  # boxes can poke slightly outside the frame
        for kind in ("text", "hands", "faces", "humans", "animals"):
            for d in r.get(kind, []):
                x, y, w, h = d["box"]
                x0, y0 = max(0.0, x), max(0.0, y)
                d["box"] = [round(x0, 4), round(y0, 4), round(min(1.0, x + w) - x0, 4), round(min(1.0, y + h) - y0, 4)]
    return results


_KEEP = re.compile(r"[\w一-鿿]+")


def norm_text(s: str) -> str:
    """Letters, digits and CJK only: OCR noise in punctuation and decorations is ignored."""
    return "".join(_KEEP.findall(s)).lower()


def same_text(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.7


def _center(box: list[float]) -> tuple[float, float]:
    return box[0] + box[2] / 2, box[1] + box[3] / 2


def text_runs(frames: list[int], dets: dict[int, dict]) -> list[dict]:
    """Group OCR lines seen at sampled frames into runs: same text, about the same place."""
    runs: list[dict] = []
    open_runs: list[dict] = []
    for f in frames:
        seen = []
        for t in dets[f].get("text", []):
            key = norm_text(t["text"])
            if len(key) < 1 or t.get("conf", 1) < 0.3:
                continue
            cx, cy = _center(t["box"])
            match = next((r for r in open_runs if r not in seen and same_text(r["key"], key)
                          and abs(r["cx"] - cx) < 0.15 and abs(r["cy"] - cy) < 0.08), None)
            if match is None:
                match = {"key": key, "texts": {}, "first_frame": f, "box": t["box"], "cx": cx, "cy": cy}
                runs.append(match)
            match["last_frame"] = f
            match["texts"][t["text"]] = match["texts"].get(t["text"], 0) + 1
            seen.append(match)
        open_runs = seen
    out = []
    for r in runs:
        out.append({"text": max(r["texts"], key=r["texts"].get), "first_frame": r["first_frame"],
                    "last_frame": r["last_frame"], "box": r["box"]})
    return out


def caption_cut_issues(cuts: list[int], dets: dict[int, dict], reach: int = 6, settle: int = 12,
                       fps: float = 24.0) -> list[dict]:
    """Captions that spill 1-`reach` frames across a cut: the previous shot's caption lingering into
    the next shot, or the next shot's caption appearing early. Needs every frame from c-reach-2 to
    c+settle. Text seen well before AND well after the cut (an info panel, a logo, a title held
    through a flash) is persistent, not a spill. OCR misses small text on single frames, so a
    one-frame gap inside a run counts as present."""
    issues = []
    far = int(round(2 * fps))
    keys = sorted(dets)

    def texts(f: int) -> list[str]:
        return [norm_text(t["text"]) for t in dets.get(f, {}).get("text", []) if norm_text(t["text"])]

    def raw(f: int, key: str) -> bool:
        return any(same_text(key, k) for k in texts(f))

    for c in cuts:
        lo, hi = c - reach - 2, c + settle
        if any(f not in dets for f in range(max(0, lo), hi + 1)) or lo < 0:
            continue
        seen = set(texts(c - 1)) | set(texts(c))
        done: list[str] = []
        for key in seen:
            if any(same_text(key, d) for d in done):
                continue
            done.append(key)

            def has(f: int) -> bool:  # bridge single-frame OCR dropouts
                return raw(f, key) or (raw(f - 1, key) and raw(f + 1, key))
            before = 0
            while c - 1 - before >= lo and has(c - 1 - before):
                before += 1
            after = 0
            while c + after <= hi and has(c + after):
                after += 1
            long_before = before > reach or any(raw(f, key) for f in keys if c - far <= f < lo)
            long_after = after > reach or any(raw(f, key) for f in keys if hi < f <= c + far)
            if long_before and long_after:
                continue  # persistent text across the cut
            if 0 < after <= reach and before > after and not long_after:
                issues.append({"type": "E13", "cut": c, "text": key, "frames": [c, c + after - 1],
                               "what": f"caption from the previous shot stays {after} frame(s) into the next shot"})
            elif 0 < before <= reach and after > before and not long_before:
                issues.append({"type": "E13", "cut": c, "text": key, "frames": [c - before, c - 1],
                               "what": f"caption of the next shot appears {before} frame(s) before the cut"})
            elif 0 < before <= reach and 0 < after <= reach and not (long_before or long_after):
                issues.append({"type": "E13", "cut": c, "text": key, "frames": [c - before, c + after - 1],
                               "what": f"text shows only {before}+{after} frame(s) around the cut: a flash, "
                                       "or a caption cut short"})
    # A 1-2 frame shot (a white or black flash) makes two cuts in a row: report a spill once, and
    # ignore text that only "appears early" on the flash frame itself.
    flash = {(a, b) for a, b in zip(cuts, cuts[1:]) if b - a <= 2}
    kept = []
    for i in issues:
        f0, f1 = i["frames"]
        if any(a <= f0 and f1 < b for a, b in flash):
            continue
        if any(k["text"] == i["text"] and k["frames"][0] <= f1 and f0 <= k["frames"][1] for k in kept):
            continue
        kept.append(i)
    return kept


def _iou(a: list[float], b: list[float]) -> float:
    ax2, ay2, bx2, by2 = a[0] + a[2], a[1] + a[3], b[0] + b[2], b[1] + b[3]
    iw = max(0.0, min(ax2, bx2) - max(a[0], b[0]))
    ih = max(0.0, min(ay2, by2) - max(a[1], b[1]))
    inter = iw * ih
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0


def sharpness(im: Image.Image) -> float:
    """Variance of a Laplacian on the grey image: low means blurred."""
    g = np.asarray(im.convert("L"), dtype=np.float32)
    if g.shape[0] < 3 or g.shape[1] < 3:
        return 0.0
    lap = 4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    return float(lap.var())


def is_blurred(im: Image.Image, box: list[float]) -> bool:
    """The detection is much softer than the sharp parts of its own frame: motion blur. Fingers in a
    blurred still look stretched or melted though they play normally, so such a tile is never evidence
    by itself. The frame's reference is its 90th-percentile 64 px block, since plain walls are soft too."""
    W, H = im.size
    x, y, w, h = box
    crop = im.crop((int(x * W), int(y * H), max(int(x * W) + 3, int((x + w) * W)), max(int(y * H) + 3, int((y + h) * H))))
    g = np.asarray(im.convert("L"))
    blocks = [sharpness(Image.fromarray(g[i:i + 64, j:j + 64]))
              for i in range(0, g.shape[0] - 63, 64) for j in range(0, g.shape[1] - 63, 64)]
    ref = float(np.percentile(blocks, 90)) if blocks else sharpness(im)
    return ref > 0 and sharpness(crop) < 0.45 * ref


def _gallery(kind: str, items: list[tuple[int, str, list[float], Path]], out: Path, info) -> list[str]:
    """Each tile is the whole frame with the detection boxed, next to the zoom. The zoom is for finding
    the spot; whether something is wrong is judged on the whole frame at normal size. 24 tiles (4 x 6) a page,
    sized so a page is one model image that is not shrunk."""
    tile = (fit_tile_width(0.5, 4, 6, 644) - 4) // 2
    font = _font(14)
    tiles = []
    for f, shot, box, img_path in items:
        im = Image.open(img_path).convert("RGB")
        W, H = im.size
        x, y, w, h = box
        side = max(w * W, h * H) * 2.2 + 40          # context around the detection, square crop
        cx, cy = (x + w / 2) * W, (y + h / 2) * H
        l, t = max(0, int(cx - side / 2)), max(0, int(cy - side / 2))
        r, b = min(W, int(cx + side / 2)), min(H, int(cy + side / 2))
        crop = im.crop((l, t, r, b))
        crop.thumbnail((tile, tile))
        whole = im.copy()
        whole.thumbnail((tile, tile))
        s = whole.width / W
        ImageDraw.Draw(whole).rectangle([x * W * s, y * H * s, (x + w) * W * s, (y + h) * H * s],
                                        outline=(230, 40, 40), width=2)
        canvas = Image.new("RGB", (tile * 2 + 4, tile), (0, 0, 0))
        canvas.paste(whole, ((tile - whole.width) // 2, (tile - whole.height) // 2))
        canvas.paste(crop, (tile + 4 + (tile - crop.width) // 2, (tile - crop.height) // 2))
        blur = " BLURRED" if is_blurred(im, box) else ""
        tiles.append(_labelled(canvas, f"{shot} f{f} {info.seconds_at(f):.2f}s [{x:.2f},{y:.2f}]{blur}", font))
    pages = []
    for p in range(0, len(tiles), 24):
        page = out / f"{kind}_{p // 24 + 1:02d}.jpg"
        _grid(tiles[p:p + 24], cols=min(4, len(tiles[p:p + 24]))).save(page, quality=88)
        pages.append(page.name)
    return pages


def pick_face_refs(frames: list[int], dets: dict[int, dict], shots: list[dict], blurred,
                   per_shot: int = 3, min_area: float = 0.002, background: float = 0.25) -> list[dict]:
    """For each shot, the frame whose sharp faces are largest, and up to `per_shot` of its faces, biggest
    first; faces under `background` of the biggest one's area are extras in the back and left out (V4 covers
    them). Faces in one frame are different people, so a row is that shot's cast at its clearest. Which
    face is which character is the agent's call (K5 identity check across shots)."""
    refs = []
    for s in shots:
        best, best_area = None, 0.0
        for f in frames:
            if not s["start_frame"] <= f <= s["end_frame"]:
                continue
            faces = [d["box"] for d in dets.get(f, {}).get("faces", [])
                     if d["box"][2] * d["box"][3] >= min_area and not blurred(f, d["box"])]
            area = sum(b[2] * b[3] for b in faces)
            if area > best_area:
                best, best_area = (f, faces), area
        if best:
            f, faces = best
            faces = sorted(faces, key=lambda b: b[2] * b[3], reverse=True)
            faces = [b for b in faces if b[2] * b[3] >= background * faces[0][2] * faces[0][3]][:per_shot]
            refs.append({"shot": s["id"], "frame": f, "boxes": faces})
    return refs


def _face_ref_sheet(refs: list[dict], imgs: dict[int, Path], out: Path, fps) -> list[str]:
    """One tile per face, every face scaled to the same size, shots in order: an identity line-up. 40 faces
    (8 x 5) a page at about 150 px, enough to tell people apart, so a page costs ~1.5k tokens."""
    tile = fit_tile_width(1.0, 8, 5, 200)
    font = _font(12)
    tiles = []
    for r in refs:
        im = Image.open(imgs[r["frame"]]).convert("RGB")
        W, H = im.size
        for i, (x, y, w, h) in enumerate(r["boxes"]):
            side = max(w * W, h * H) * 1.6
            cx, cy = (x + w / 2) * W, (y + h / 2) * H
            crop = im.crop((max(0, int(cx - side / 2)), max(0, int(cy - side / 2)),
                            min(W, int(cx + side / 2)), min(H, int(cy + side / 2))))
            crop = crop.resize((tile, max(1, round(crop.height * tile / max(1, crop.width)))), Image.LANCZOS)
            sq = Image.new("RGB", (tile, tile), (0, 0, 0))
            sq.paste(crop, (0, (tile - crop.height) // 2))
            tiles.append(_labelled(sq, f"{r['shot']} f{r['frame']} #{i + 1}", font))
    pages = []
    for p in range(0, len(tiles), 40):
        page = out / f"face_refs_{p // 40 + 1:02d}.jpg"
        _grid(tiles[p:p + 40], cols=min(8, len(tiles[p:p + 40]))).save(page, quality=88)
        pages.append(page.name)
    return pages


def pick_languages(images: list[Path], backend: str = "vision") -> str:
    """Vision reads mostly the first language it is given: Chinese first loses Japanese kana, and a
    Korean or Japanese reader garbles Chinese. Read a few frames with each and keep the one that
    reads the most text confidently; Chinese stays unless another is clearly better. The portable OCR
    model reads Chinese and Latin script only, so there is nothing to pick."""
    if backend != "vision":
        return DEFAULT_LANGUAGES
    probe_imgs = images[:: max(1, len(images) // 8)][:8]
    score = {}
    for langs in ("zh-Hans,en-US", "ja-JP,en-US", "ko-KR,en-US"):
        rows = detect(probe_imgs, langs, backend)
        if any(not r.get("error") for r in rows):
            score[langs] = sum(t.get("conf", 0) * len(t["text"]) for r in rows if not r.get("error")
                               for t in r["text"])
    if not score:
        return DEFAULT_LANGUAGES  # the main pass will report the affected frame numbers
    best = max(score, key=score.get)
    if DEFAULT_LANGUAGES not in score or (score[best] >= 40 and score[best] >= 1.5 * score[DEFAULT_LANGUAGES]):
        return best
    return DEFAULT_LANGUAGES


def _remap_roi(det: dict, roi: list[float]) -> dict:
    """Map boxes and hand joints from an ROI crop [rx, ry, rw, rh] back to full-frame fractions."""
    rx, ry, rw, rh = roi
    out = dict(det)
    for kind in ("text", "hands", "faces", "humans", "animals"):
        mapped = []
        for d in det.get(kind, []):
            bx, by, bw, bh = d["box"]
            item = {**d, "box": [round(rx + bx * rw, 4), round(ry + by * rh, 4),
                                 round(bw * rw, 4), round(bh * rh, 4)]}
            if kind == "hands" and "joints" in d:
                item["joints"] = [[round(rx + jx * rw, 4), round(ry + jy * rh, 4)] for jx, jy in d["joints"]]
            mapped.append(item)
        out[kind] = mapped
    return out


def interaction_windows(frames: list[int], dets: dict[int, dict], shots: list[dict], fps,
                        step: int) -> list[dict]:
    """Frame spans where detected hands enter the chest-to-waist torso workspace (holding props,
    fastening/opening clothes, clasping hands), excluding passive arms hanging past the hips or
    outstretched wide to the sides. Candidates for `frames --step 3` K1/K3 review."""
    windows: list[dict] = []
    max_gap = max(2, int(round(2.2 * step)))
    for s in shots:
        a, b = s["start_frame"], s["end_frame"]
        sf = [f for f in frames if a <= f <= b]
        hits: list[tuple[int, int, list[list[float]]]] = []
        for f in sf:
            faces = dets.get(f, {}).get("faces", [])
            if not faces:
                near = [g for g in sf if abs(g - f) <= max_gap and dets.get(g, {}).get("faces")]
                if near:
                    faces = dets[min(near, key=lambda g: abs(g - f))]["faces"]
            tboxes: list[list[float]] = []
            for fc in faces:
                fx, fy, fw, fh = fc["box"]
                tx, ty = max(0.0, fx - 0.75 * fw), max(0.0, fy + 0.95 * fh)
                tboxes.append([tx, ty, min(1.0 - tx, 2.5 * fw), min(1.0 - ty, 3.2 * fh)])
            if not tboxes:
                for hm in dets.get(f, {}).get("humans", []):
                    hx, hy, hw, hh = hm["box"]
                    tboxes.append([hx + 0.16 * hw, hy + 0.16 * hh, 0.68 * hw, 0.38 * hh])
            if not tboxes:
                continue
            active, used_boxes = 0, []
            for hd in dets.get(f, {}).get("hands", []):
                hb = hd["box"]
                cx, cy = _center(hb)
                matched = [tb for tb in tboxes if (tb[0] <= cx <= tb[0] + tb[2] and tb[1] <= cy <= tb[1] + tb[3])
                           or (_iou(hb, tb) >= 0.08 and cy <= tb[1] + tb[3])]
                if matched:
                    active += 1
                    used_boxes.extend([hb, *matched])
            if active:
                hits.append((f, active, used_boxes))
        spans: list[list[tuple[int, int, list[list[float]]]]] = []
        for h in hits:
            if spans and h[0] - spans[-1][-1][0] <= max_gap:
                spans[-1].append(h)
            else:
                spans.append([h])
        for sp in spans:
            lo = max(a, sp[0][0] - step)
            hi = min(b, sp[-1][0] + step)
            all_b = [bx for _, _, bxs in sp for bx in bxs]
            x0 = max(0.0, min(bx[0] for bx in all_b))
            y0 = max(0.0, min(bx[1] for bx in all_b))
            x1 = min(1.0, max(bx[0] + bx[2] for bx in all_b))
            y1 = min(1.0, max(bx[1] + bx[3] for bx in all_b))
            windows.append({
                "shot": s["id"],
                "frames": [lo, hi],
                "seconds": [_sec(lo, fps), _sec(hi, fps)],
                "hands_max": max(c for _, c, _ in sp),
                "box": [round(x0, 4), round(y0, 4), round(x1 - x0, 4), round(y1 - y0, 4)],
            })
    return windows


def look(input_path: str | Path, out_dir: str | Path, scan_json: str | Path | None = None, every: float = 0.5,
         languages: str = "auto", roi: list[float] | None = None, backend: str | None = None) -> dict:
    src = Path(input_path)
    backend = resolve_backend(backend)
    if backend == "portable" and languages != "auto" and not languages.split(",")[0].lower().startswith(("zh", "en")):
        print(f"warning: the portable OCR reads Chinese and English only; --languages {languages} is ignored",
              file=sys.stderr)
        languages = "auto"
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if roi is not None:
        _crop_expr(roi)
    info = probe(src)
    fps = info.fps
    peak_frames: set[int] = set()
    if scan_json:
        scan_data = json.loads(Path(scan_json).read_text(encoding="utf-8"))
        if roi is None and scan_data.get("roi"):
            roi = [float(v) for v in scan_data["roi"]]
            _crop_expr(roi)
        n = int(scan_data.get("input", {}).get("frames") or count_frames(src))
        shots = scan_data["shots"]
        cuts = [s["start_frame"] for s in shots[1:]]
        for s in shots:
            peak_frames.update(f for f in s.get("motion_peaks", []) if 0 <= f < n)
    else:
        signals = scan_signals(src, roi=roi)
        n = len(signals["thumbs"]) if len(signals["thumbs"]) > 0 else count_frames(src)
        cuts = [c for c in signals["cuts"] if 0 < c < n]
        bounds = [0, *cuts, n]
        shots = [{"id": f"S{i + 1:03d}", "start_frame": bounds[i], "end_frame": bounds[i + 1] - 1}
                 for i in range(len(bounds) - 1)]

    def shot_of(f: int) -> str:
        return next((s["id"] for s in shots if s["start_frame"] <= f <= s["end_frame"]), "")

    step = max(1, int(round(every * float(fps))))
    vision_grid = sorted(set(range(0, n, step)) | peak_frames)
    sampled = set(vision_grid)
    for c in cuts:  # every frame near a cut, for captions that cross it
        sampled.update(f for f in range(c - 8, c + 13) if 0 <= f < n)
    frames = sorted(sampled)
    width = min(1920, info.width)
    with tempfile.TemporaryDirectory(prefix="fixslop-look-") as tmp:
        imgs = extract_frames(src, frames, width, Path(tmp))
        vision_imgs = imgs
        if roi:
            rx, ry, rw, rh = roi
            roi_dir = Path(tmp) / "roi"
            roi_dir.mkdir(parents=True, exist_ok=True)
            vision_imgs = {}
            for f in frames:
                im = Image.open(imgs[f]).convert("RGB")
                W, H = im.size
                box_px = (int(round(rx * W)), int(round(ry * H)),
                          max(int(round(rx * W)) + 2, int(round((rx + rw) * W))),
                          max(int(round(ry * H)) + 2, int(round((ry + rh) * H))))
                p = roi_dir / f"r{f:06d}.jpg"
                im.crop(box_px).save(p, quality=92)
                vision_imgs[f] = p
        if languages == "auto":
            languages = pick_languages([vision_imgs[f] for f in vision_grid], backend)
        results = detect([vision_imgs[f] for f in frames], languages, backend)
        failed = [{"frame": f, "shot": shot_of(f), "error": row["error"]}
                  for f, row in zip(frames, results, strict=True) if row.get("error")]
        dets = {f: (_remap_roi(row, roi) if roi else row)
                for f, row in zip(frames, results) if not row.get("error")}
        if not dets:
            reason = f"f{failed[0]['frame']} ({failed[0]['error']})" if failed else "no frames sampled"
            raise MediaError(f"{backend} failed on all {len(frames)} sampled frames, first failure at {reason}")
        # Never infer a caption boundary from a failed read or span a gap with a text run.
        runs = text_runs(frames, {f: dets.get(f, {}) for f in frames})
        caption_issues = caption_cut_issues(cuts, dets, fps=float(fps))
        vision_grid = [f for f in vision_grid if f in dets]
        checked = {shot_of(f) for f in vision_grid} - {r["shot"] for r in failed}
        interactions = interaction_windows(vision_grid, dets, shots, fps, step)
        if info.frame_times:
            for window in interactions:
                window["seconds"] = [info.seconds_at(f) for f in window["frames"]]
        galleries, counts, found = {}, {}, {}
        for kind in ("hands", "faces"):
            kept: list[tuple[int, str, list[float], Path]] = []
            for f in vision_grid:
                shot = shot_of(f)
                for d in dets[f].get(kind, []):
                    box = d["box"]
                    if any(k[1] == shot and _iou(k[2], box) > 0.4 for k in kept[-6:]):
                        continue  # the same hand or face as a moment ago
                    kept.append((f, shot, box, imgs[f]))
            counts[kind] = len(kept)
            found[kind] = [{"frame": f, "shot": shot, "box": box,
                            "blurred": is_blurred(Image.open(img).convert("RGB"), box)} for f, shot, box, img in kept]
            galleries[kind] = _gallery(kind, kept, out, info) if kept else []
        blur_cache: dict[tuple, bool] = {}

        def blurred(f: int, box: list[float]) -> bool:
            key = (f, tuple(box))
            if key not in blur_cache:
                blur_cache[key] = is_blurred(Image.open(imgs[f]).convert("RGB"), box)
            return blur_cache[key]
        refs = pick_face_refs(vision_grid, dets, shots, blurred)
        ref_pages = _face_ref_sheet(refs, imgs, out, fps) if refs else []
        humans_per_shot: dict[str, int] = {}
        for f in vision_grid:
            if dets[f].get("humans"):
                humans_per_shot[shot_of(f)] = max(humans_per_shot.get(shot_of(f), 0), len(dets[f]["humans"]))
    report = {
        "schema": LOOK_SCHEMA,
        "input": str(src),
        **({"roi": [round(float(v), 4) for v in roi]} if roi else {}),
        "sampled_every_s": every,
        "backend": backend,
        "ocr_languages": languages,
        "frames_examined": len(dets),
        "failed_frames": failed,
        "shots_incomplete": [s["id"] for s in shots if s["id"] not in checked],
        "text": [{**r, "shot": shot_of(r["first_frame"]), "first_s": info.seconds_at(r["first_frame"]),
                  "last_s": info.seconds_at(r["last_frame"])} for r in runs],
        "caption_cut_issues": caption_issues,
        "interaction_windows": interactions,
        "hands": found["hands"],
        "faces": found["faces"],
        "hands_gallery": galleries["hands"],
        "faces_gallery": galleries["faces"],
        "face_refs": refs,
        "face_refs_gallery": ref_pages,
        "image_cost": image_cost(out, {"face_refs": ref_pages, "hands": galleries["hands"],
                                       "faces": galleries["faces"]}),
        "counts": {**counts, "shots_with_human_bodies": len(humans_per_shot),
                   "interaction_windows": len(interactions)},
        "note": "candidates only. OCR misreads stylised text; hand and face detectors miss partial or edge "
                "hands and fire on cartoon or humanised animal characters. Look at every gallery tile, but the zoom "
                "only finds the spot: judge on the whole frame and in `frames --step 3` playback at normal size. "
                "Tiles marked BLURRED are motion blur; fingers there look long or melted though they play normally."
                + (" No human bodies were detected anywhere: hand hits are most likely paws or cartoon hands."
                   if not humans_per_shot and found["hands"] else ""),
    }
    (out / "look.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report
