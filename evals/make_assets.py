#!/usr/bin/env python3
"""Render README assets from the real demo run. Every pixel/character comes from evals/demo outputs."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
DEMO, ASSETS = ROOT / "evals" / "demo", ROOT / "docs" / "assets"
W, H = 320, 180


def frames(path: Path) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3)


def label(frame: np.ndarray, text: str) -> Image.Image:
    img = Image.fromarray(frame)
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, H - 15, W, H), fill=(0, 0, 0))
    draw.text((4, H - 13), text, fill=(255, 255, 255))
    return img


def gif() -> None:
    a, b = frames(DEMO / "input.mp4"), frames(DEMO / "repaired.mp4")
    out = []
    for i in range(10, 112):
        canvas = Image.new("RGB", (W * 2 + 4, H), (255, 255, 255))
        canvas.paste(label(a[i], f"BEFORE (synthetic) f{i}"), (0, 0))
        canvas.paste(label(b[i], f"AFTER FixSlop f{i}"), (W + 4, 0))
        out.append(canvas.quantize(colors=96, dither=Image.Dither.NONE))
    out[0].save(ASSETS / "demo.gif", save_all=True, append_images=out[1:], duration=83, loop=0, optimize=True)


def terminal(log: Path) -> None:
    lines = [l.rstrip() for l in log.read_text().splitlines()]
    keep = [l for l in lines if not l.startswith("Detectors cover") and not l.startswith("|---")]
    font = ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", 15)
    cw = font.getlength("M")
    width = int(max(len(l) for l in keep) * cw) + 40
    img = Image.new("RGB", (width, 22 * len(keep) + 54), (24, 26, 31))
    d = ImageDraw.Draw(img)
    d.text((20, 10), "Real CLI output, FixSlop v0.1.0, synthetic demo clip, 2026-11-22", font=font, fill=(150, 156, 168))
    for n, line in enumerate(keep):
        color = (126, 214, 150) if line.startswith("$") or "fixed" in line or "Verdict" in line else (225, 228, 235)
        if "needs_confirmation" in line:
            color = (240, 196, 110)
        d.text((20, 40 + 22 * n), line, font=font, fill=color)
    img.save(ASSETS / "terminal.png", optimize=True)


if __name__ == "__main__":
    ASSETS.mkdir(parents=True, exist_ok=True)
    gif()
    terminal(Path(sys.argv[1]))
    Image.open(DEMO / "comparison.jpg").save(ASSETS / "before-after.jpg", quality=90)
