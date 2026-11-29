"""Blind review sheets: the original and a repair of the same frames, as rows X and Y in random
order, so a reviewer who did not make the repair can say which looks better without knowing
which is which. The answer key is written to a separate file the reviewer must not open."""

from __future__ import annotations

import json
import random
from pathlib import Path

from PIL import Image, ImageDraw

from .timeline import _font, extract_frames


def blind_sheet(original: str | Path, repaired: str | Path, frames: list[int], out: str | Path,
                repaired_frames: list[int] | None = None, box: list[float] | None = None, width: int = 300,
                seed: int | None = None) -> dict:
    """repaired_frames: frame numbers in the repaired file when its timing differs (cuts)."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    rframes = repaired_frames or frames
    rng = random.Random(seed)
    swap = rng.random() < 0.5
    import tempfile
    with tempfile.TemporaryDirectory(prefix="fixslop-blind-") as tmp:
        a = extract_frames(original, frames, width, Path(tmp) / "a", box)
        b = extract_frames(repaired, rframes, width, Path(tmp) / "b", box)
        rows = [("X", [Image.open(b[f]).convert("RGB") for f in rframes]),
                ("Y", [Image.open(a[f]).convert("RGB") for f in frames])] if swap else \
               [("X", [Image.open(a[f]).convert("RGB") for f in frames]),
                ("Y", [Image.open(b[f]).convert("RGB") for f in rframes])]
        font = _font(28)
        tw, th = rows[0][1][0].size
        cols = min(9, max(len(r[1]) for r in rows))
        nrow = (max(len(r[1]) for r in rows) + cols - 1) // cols
        sheet = Image.new("RGB", (80 + cols * tw, 2 * nrow * th + 12), "white")
        d = ImageDraw.Draw(sheet)
        for k, (label, ims) in enumerate(rows):
            y0 = k * (nrow * th + 12)
            d.text((24, y0 + 10), label, font=font, fill="black")
            for i, im in enumerate(ims):
                sheet.paste(im, (80 + (i % cols) * tw, y0 + (i // cols) * th))
        sheet.save(out, quality=88)
    key = {"sheet": out.name, "X": "repaired" if swap else "original", "Y": "original" if swap else "repaired"}
    kp = key_path(out)
    kp.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".key.json").unlink(missing_ok=True)  # an older key in plain sight, maybe for another order
    kp.write_text(json.dumps(key, indent=2), encoding="utf-8")
    return key


def key_path(sheet: str | Path) -> Path:
    """Where a sheet's answer key lives: a hidden folder beside it, so listing the sheet's folder, as a
    reviewer handed the image might, does not show the answer."""
    sheet = Path(sheet)
    return sheet.parent / ".keys" / f"{sheet.stem}.key.json"
