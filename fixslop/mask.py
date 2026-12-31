"""Per-frame masks for local repairs: track one object (a stray hand, a prop) through a frame range
with SAM 2.1, run in the user's own Python, and write a lossless grey mask clip that `render` uses
to change only the pixels inside it."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from .media import MediaError, probe
from .timeline import FFV1, _require_cfr, _fps_str, _grid, _labelled, _font, _run, _sec, count_frames, count_packets

MASK_SCHEMA = "fixslop.mask/v1"
TRACKER = Path(__file__).parent / "native" / "sam_track.py"
WORK_SIDE = 1024  # SAM 2 resizes to 1024 internally; larger frames only cost time


def sam_python() -> str:
    exe = os.environ.get("FIXSLOP_SAM_PYTHON")
    if exe and Path(exe).exists():
        return exe
    raise MediaError("`mask` needs SAM 2.1 in a Python of your own: create a venv, "
                     "`pip install torch torchvision 'transformers>=4.56'`, then set FIXSLOP_SAM_PYTHON "
                     "to its python. First run downloads facebook/sam2.1-hiera-tiny (about 160 MB, Apache-2.0)")


def _iou(a, b) -> float:
    ax2, ay2, bx2, by2 = a[0] + a[2], a[1] + a[3], b[0] + b[2], b[1] + b[3]
    iw = max(0.0, min(ax2, bx2) - max(a[0], b[0]))
    ih = max(0.0, min(ay2, by2) - max(a[1], b[1]))
    inter = iw * ih
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0


def hand_prompt(image: Path, near: list[float] | None, backend: str | None = None) -> dict:
    """Seed from detected hand joints (the `look` backend: Apple Vision or the portable models): points
    on the fingers keep SAM on the hand instead of the sleeve, which a box alone tends to pick."""
    from .look import detect, resolve_backend
    result = detect([image], backend=resolve_backend(backend))[0]
    if result.get("error"):
        raise MediaError(f"hand detection failed on the seed frame ({result['error']}); give --points instead")
    hands = result["hands"]
    if not hands:
        raise MediaError("no hand detected on the seed frame; give --points on the fingers instead")
    if near:
        pick = max(hands, key=lambda h: _iou(h["box"], near))
        if _iou(pick["box"], near) == 0:
            raise MediaError("no detected hand overlaps --box on the seed frame; give --points instead")
    else:
        pick = max(hands, key=lambda h: h["box"][2] * h["box"][3])
    return {"box": pick["box"], "points": pick.get("joints", [])}


def _keep_touching(m: np.ndarray, guide: np.ndarray) -> np.ndarray:
    """Keep only the connected parts of mask `m` that touch `guide`; drops look-alike blobs
    elsewhere (the other hand, a patch of similar colour)."""
    img = Image.fromarray(m.astype(np.uint8) * 255).copy()  # fromarray can share read-only memory
    from PIL import ImageDraw
    ys, xs = np.nonzero(m & guide)
    for y, x in zip(ys[::7], xs[::7]):
        if img.getpixel((int(x), int(y))) == 255:
            ImageDraw.floodfill(img, (int(x), int(y)), 128)
    return np.asarray(img) == 128


def single_object(masks: list[np.ndarray], seed: int, prompt_px: dict, reach: int) -> list[np.ndarray]:
    """Walk out from the seed frame both ways, keeping only the parts connected to what was kept on
    the neighbouring frame (grown by `reach` pixels for motion)."""
    h, w = masks[seed].shape
    guide = np.zeros((h, w), bool)
    if prompt_px.get("box"):
        x1, y1, x2, y2 = (int(v) for v in prompt_px["box"])
        guide[max(0, y1):y2, max(0, x1):x2] = True
    for x, y in prompt_px.get("points", []):
        guide[min(h - 1, max(0, int(y))), min(w - 1, max(0, int(x)))] = True
    out = list(masks)
    out[seed] = _keep_touching(masks[seed], guide)
    size = reach * 2 + 1
    for order in (range(seed + 1, len(masks)), range(seed - 1, -1, -1)):
        prev = out[seed]
        for i in order:
            g = np.asarray(Image.fromarray(prev.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(size))) > 0
            kept = _keep_touching(masks[i], g)
            out[i] = kept
            if kept.any():
                prev = kept
    return out


def _sheet(frames: list[Path], masks: list[Path], labels: list[str], dest: Path) -> None:
    tiles, font = [], _font(15)
    for f, m, label in zip(frames, masks, labels):
        a = np.asarray(Image.open(f).convert("RGB")).astype(np.float32)
        k = np.asarray(Image.open(m).convert("L"))[..., None] / 255.0 * 0.6
        a = a * (1 - k) + np.array([255, 0, 80], np.float32) * k
        im = Image.fromarray(a.astype(np.uint8))
        im.thumbnail((360, 360))
        tiles.append(_labelled(im, label, font))
    _grid(tiles, cols=6).save(dest, quality=88)


def mask(input_path: str | Path, start: int, end: int, out_dir: str | Path, seed: int | None = None,
         box: list[float] | None = None, points: list[list[float]] | None = None, hand: bool = False,
         grow: int = 12, feather: int = 4, model: str = "facebook/sam2.1-hiera-tiny", device: str = "auto",
         keep_all: bool = False, backend: str | None = None) -> dict:
    """box and points are fractions of the frame; grow and feather are pixels of the full frame."""
    src = Path(input_path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    info = probe(src)
    _require_cfr(info, src)
    n = count_frames(src)
    if not 0 <= start <= end < n:
        raise ValueError(f"range {start}-{end} outside source frames 0..{n - 1}")
    seed = start if seed is None else seed
    if not start <= seed <= end:
        raise ValueError(f"seed frame {seed} must be inside {start}-{end}")
    if not (box or points or hand):
        raise ValueError("give --box, --points or --hand to say what to track")
    py = sam_python()
    W, H = info.width, info.height
    scale = min(1.0, WORK_SIDE / max(W, H))
    w, h = max(2, int(W * scale) // 2 * 2), max(2, int(H * scale) // 2 * 2)
    count = end - start + 1
    with tempfile.TemporaryDirectory(prefix="fixslop-mask-") as tmp:
        t = Path(tmp)
        fdir, mdir = t / "frames", t / "masks"
        fdir.mkdir()
        _run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vf",
              f"select='between(n\\,{start}\\,{end})',scale={w}:{h}", "-fps_mode", "passthrough",
              str(fdir / "%06d.png")])
        frames = sorted(fdir.glob("[!.]*.png"))
        if len(frames) != count:
            raise MediaError(f"extracted {len(frames)} frames for {start}-{end}, expected {count}")
        seed_img = frames[seed - start]
        prompt = {"box": None, "points": []}
        if hand:
            prompt = hand_prompt(seed_img, box, backend)
        else:
            prompt["box"] = box
        if points:
            prompt["points"] = [*prompt["points"], *points]
        px = {"box": None, "points": [[x * w, y * h] for x, y in prompt["points"]]}
        if prompt["box"]:
            bx, by, bw, bh = prompt["box"]
            px["box"] = [bx * w, by * h, (bx + bw) * w, (by + bh) * h]
        (t / "prompt.json").write_text(json.dumps(px), encoding="utf-8")
        proc = subprocess.run([py, str(TRACKER), str(fdir), str(mdir), str(seed - start), str(t / "prompt.json"),
                               model, device], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise MediaError(f"SAM tracker failed: {proc.stderr.strip()[-600:]}")
        stats = json.loads(proc.stdout.strip().splitlines()[-1])
        # grow at work resolution so the repair covers the object's soft edge and motion blur
        g = max(1, int(round(grow * w / W))) * 2 + 1
        areas, empty = [], []
        mpaths = sorted(mdir.glob("[!.]*.png"))
        raw = [np.asarray(Image.open(mp).convert("L")) > 0 for mp in mpaths]
        if not keep_all:
            raw = single_object(raw, seed - start, px, reach=max(8, w // 40))
        for i, mp in enumerate(mpaths):
            m = Image.fromarray(raw[i].astype(np.uint8) * 255)
            if g > 1:
                m = m.filter(ImageFilter.MaxFilter(g))
            m.save(mp)
            a = float(np.asarray(m).mean() / 255)
            areas.append(round(a * 100, 3))
            if a == 0:
                empty.append(start + i)
        clip = out / "mask.mkv"
        blur = f",gblur=sigma={feather / 2}" if feather > 0 else ""
        _run(["ffmpeg", "-v", "error", "-y", "-framerate", _fps_str(info.fps), "-i", str(mdir / "%06d.png"),
              "-vf", f"scale={W}:{H}:flags=bilinear,format=gray{blur}", "-r", _fps_str(info.fps), *FFV1,
              str(clip)])
        if count_packets(clip) != count:
            raise MediaError("mask clip frame count does not match the range")
        picks = sorted({round(i * (count - 1) / 11) for i in range(12)}) if count > 1 else [0]
        _sheet([frames[i] for i in picks], [mpaths[i] for i in picks],
               [f"f{start + i} {_sec(start + i, info.fps):.2f}s" for i in picks], out / "mask_sheet.jpg")
    report = {
        "schema": MASK_SCHEMA, "input": str(src), "range": [start, end], "seed": seed,
        "prompt": {"box": prompt["box"], "points": len(prompt["points"]), "from": "hand" if hand else "user"},
        "single_object": not keep_all,
        "mask": clip.name, "sheet": "mask_sheet.jpg", "grow_px": grow, "feather_px": feather,
        "area_pct": {"min": min(areas), "max": max(areas), "median": float(np.median(areas))},
        "empty_frames": empty, "tracker": stats,
        "use": {"mask": str(clip.resolve()), "covers": [start, end]},
        "note": "look at mask_sheet.jpg: the mask must cover the whole object on every tile. Empty frames "
                "mean tracking lost the object (or it left the frame).",
    }
    (out / "mask.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report
