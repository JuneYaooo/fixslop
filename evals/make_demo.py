#!/usr/bin/env python3
"""Build the SYNTHETIC README demo: one self-generated clip with five injected defects, then run the real CLI."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "evals")]
import synth  # noqa: E402
from fixslop.cli import main as cli  # noqa: E402

OUT = ROOT / "evals" / "demo"
OUT.mkdir(parents=True, exist_ok=True)
frames, audio, _, cuts = synth.render_clip(4242, ["pan", "drift"])
clean = frames.copy()
frames[18] = np.roll(frames[18][:, :, ::-1], (60, 106), (0, 1))
for k, i in enumerate(range(32, 52)):
    frames[i] = np.clip(frames[i].astype(np.float32) * (1.12 if k % 2 else 0.88), 0, 255).astype(np.uint8)
tint = np.array([0.88, 1.02, 1.16], dtype=np.float32)
for i in range(72, 92):
    frames[i] = np.clip(frames[i].astype(np.float32) * tint, 0, 255).astype(np.uint8)
frames[104:106] = frames[103]
shift = int(0.2 * synth.SR)
late = np.zeros_like(audio)
late[shift:] = audio[:-shift]
truth = [
    {"defect": "glitch_frames", "start": 18, "end": 19}, {"defect": "flicker", "start": 32, "end": 52},
    {"defect": "color_jump", "start": 72, "end": 92}, {"defect": "dropped_frames", "start": 104, "end": 106},
    {"defect": "audio_offset", "start": 0, "end": 120, "offset_ms": 200},
]
synth.encode(frames, late, OUT / "input.mp4")
(OUT / "truth.json").write_text(json.dumps({"data": "SYNTHETIC", "cuts": cuts, "labels": truth}, indent=2) + "\n")
print("$ fixslop diagnose input.mp4")
cli(["diagnose", str(OUT / "input.mp4"), "-o", str(OUT)])
print("$ fixslop fix input.mp4 --approve-safe")
code = cli(["fix", str(OUT / "input.mp4"), "--report", str(OUT / "report.json"), "-o", str(OUT), "--approve-safe"])
(OUT / "repaired_master.mkv").unlink(missing_ok=True)
raise SystemExit(code)
