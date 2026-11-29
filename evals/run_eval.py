#!/usr/bin/env python3
"""Run the SYNTHETIC FixSlop benchmark on one split and write per-case judgments plus a summary.

Thresholds are tuned on `dev` only. `holdout` uses different seeds and is run after tuning.
"""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "evals")]

import synth  # noqa: E402
from fixslop import __version__  # noqa: E402
from fixslop.media import decode, probe  # noqa: E402
from fixslop.pipeline import diagnose, fix  # noqa: E402

DEFECTS = ["glitch_noise", "glitch_shift", "glitch_black", "glitch_long", "flicker", "color_jump", "dropped",
           "audio_offset"]
SCENES = [["pan"], ["fast"], ["slow", "pan"], ["grain"], ["drift", "pan"], ["pan", "fast", "slow"]]
CONTROLS = [["pan"], ["fast"], ["slow"], ["static"], ["grain"], ["fade"], ["drift"], ["pan", "fast"],
            ["pan", "slow", "fast", "grain"]]
HARD_NEGATIVES = ["intentional_flash", "intentional_hold", "intentional_grade", "intentional_cutaway"]
# holdout (500000) was consumed before a flicker bug fix; holdout2 is the fresh, final split.
SPLIT_SEEDS = {"dev": 1000, "holdout": 500000, "holdout2": 900000}


def build_cases(split: str) -> list[dict]:
    base = SPLIT_SEEDS[split]
    cases: list[dict] = []
    for d, defect in enumerate(DEFECTS):
        for s, scene in enumerate(SCENES):
            cases.append({"id": f"{split}-{defect}-{s}", "split": split, "seed": base + d * 100 + s, "scene": scene,
                          "inject": defect, "kind": "defect"})
    for rep in range(3):
        for c, scene in enumerate(CONTROLS):
            cases.append({"id": f"{split}-clean-{c}-{rep}", "split": split, "seed": base + 5000 + rep * 100 + c,
                          "scene": scene, "inject": None, "kind": "clean"})
    for h, name in enumerate(HARD_NEGATIVES):
        for rep in range(4):
            cases.append({"id": f"{split}-{name}-{rep}", "split": split, "seed": base + 7000 + h * 100 + rep,
                          "scene": ["pan"], "inject": name, "kind": "hard_negative"})
    return cases


def make_hard_negative(frames: np.ndarray, name: str, rng: np.random.Generator) -> np.ndarray:
    frames = frames.copy()
    n = len(frames)
    if name == "intentional_flash":
        a = int(rng.integers(30, n - 30))
        for i in range(a, a + 2):
            frames[i] = np.clip(frames[i].astype(np.float32) * 1.7, 0, 255).astype(np.uint8)
    elif name == "intentional_hold":
        a = int(rng.integers(30, n - 50))
        frames[a : a + 24] = frames[a - 1]
    elif name == "intentional_grade":
        a = int(rng.integers(40, n - 40))
        tint = np.array([1.12, 1.0, 0.88], dtype=np.float32)
        frames[a:] = np.clip(frames[a:].astype(np.float32) * tint, 0, 255).astype(np.uint8)
    elif name == "intentional_cutaway":
        a = int(rng.integers(30, n - 30))
        insert, _ = synth.render_shot(rng, 8, "pan", 0)
        frames[a : a + 8] = insert
    return frames


def psnr(a: np.ndarray, b: np.ndarray) -> float:
    mse = float(np.mean((a.astype(np.float32) - b.astype(np.float32)) ** 2))
    return 99.0 if mse <= 1e-9 else round(10 * np.log10(255**2 / mse), 3)


def judge(findings: list[dict], labels: list[dict]) -> dict:
    tp_all, tp_safe = 0, 0
    fp_all, fp_safe = 0, 0
    matched: set[int] = set()
    matched_safe: set[int] = set()
    rows = []
    for f in findings:
        hit = next((k for k, l in enumerate(labels) if l["defect"] == f["defect"]
                    and f["start_frame"] < l["end"] and l["start"] < f["end_frame"]), None)
        safe = f["status"] == "safe_to_fix"
        if hit is None:
            fp_all += 1
            fp_safe += int(safe)
        else:
            tp_all += 1
            tp_safe += int(safe)
            matched.add(hit)
            if safe:
                matched_safe.add(hit)
        rows.append({"id": f["id"], "defect": f["defect"], "start": f["start_frame"], "end": f["end_frame"],
                     "confidence": f["confidence"], "status": f["status"], "correct": hit is not None})
    return {"tp_all": tp_all, "fp_all": fp_all, "tp_safe": tp_safe, "fp_safe": fp_safe,
            "labels": len(labels), "labels_found": len(matched), "labels_found_safe": len(matched_safe), "findings": rows}


def run_case(case: dict, work_root: str) -> dict:
    work = Path(work_root) / case["id"]
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    frames, audio, _events, cuts = synth.render_clip(case["seed"], case["scene"])
    rng = np.random.default_rng(case["seed"] + 77)
    labels: list[dict] = []
    corrupted, corrupted_audio = frames, audio
    if case["kind"] == "defect":
        corrupted, corrupted_audio, labels = synth.inject(frames, audio, case["inject"], rng, cuts)
    elif case["kind"] == "hard_negative":
        corrupted = make_hard_negative(frames, case["inject"], rng)
    clip = work / "input.mp4"
    clean = work / "clean.mp4"
    synth.encode(corrupted, corrupted_audio, clip)
    synth.encode(frames, audio, clean)
    report = diagnose(clip, work / "out")
    verdict = judge(report["findings"], labels)
    result = {**case, **verdict, "truth": labels, "repair": None}
    if report["summary"]["safe_to_fix"]:
        audit = fix(clip, report, work / "out", approve_safe=True)
        result["repair"] = repair_metrics(audit, clip, clean, work, labels)
    shutil.rmtree(work, ignore_errors=True)
    return result


def repair_metrics(audit: dict, clip: Path, clean: Path, work: Path, labels: list[dict]) -> dict:
    p = audit["preservation"]
    out = {"verdict": audit["verdict"], "outcomes": [r["outcome"] for r in audit["repairs"]],
           "methods": [r["method"] for r in audit["repairs"]],
           "untouched_compared": p["untouched_frames_compared"], "untouched_identical": p["untouched_frames_identical"],
           "frames_changed": p["frames_changed_by_repair"], "offset_seconds": None}
    for r in audit["repairs"]:
        if r["method"] == "audio_shift":
            out["offset_seconds"] = r.get("offset_seconds")
    frame_labels = [l for l in labels if l["defect"] != "audio_offset"]
    if frame_labels and p["frames_removed"] == 0:
        info = probe(clip)
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            a = decode(clip, Path(tmp) / "a.yuv", info)
            b = decode(work / "out" / "repaired_master.mkv", Path(tmp) / "b.yuv", info)
            c = decode(clean, Path(tmp) / "c.yuv", info)
            label = frame_labels[0]
            ids = range(label["start"], label["end"])
            out["psnr_to_clean_before"] = round(float(np.mean([psnr(a.raw(i), c.raw(i)) for i in ids])), 2)
            out["psnr_to_clean_after"] = round(float(np.mean([psnr(b.raw(i), c.raw(i)) for i in ids])), 2)
    return out


def rate(num: int, den: int) -> float | None:
    return None if den == 0 else round(num / den, 4)


def wilson(num: int, den: int) -> list[float] | None:
    if den == 0:
        return None
    z, p = 1.96, num / den
    d = 1 + z * z / den
    centre = (p + z * z / (2 * den)) / d
    half = z * np.sqrt(p * (1 - p) / den + z * z / (4 * den * den)) / d
    return [round(float(centre - half), 4), round(float(centre + half), 4)]


def aggregate(rows: list[dict]) -> dict:
    t = defaultdict(int)
    per = defaultdict(lambda: defaultdict(int))
    for r in rows:
        for key in ("tp_all", "fp_all", "tp_safe", "fp_safe", "labels", "labels_found", "labels_found_safe"):
            t[key] += r[key]
        if r["kind"] == "defect":
            p = per[r["inject"]]
            p["cases"] += 1
            for key in ("tp_all", "fp_all", "tp_safe", "fp_safe", "labels", "labels_found", "labels_found_safe"):
                p[key] += r[key]
            rep = r.get("repair")
            if rep and "fixed" in rep["outcomes"]:
                p["repaired"] += 1
    clean = [r for r in rows if r["kind"] == "clean"]
    hard = [r for r in rows if r["kind"] == "hard_negative"]
    repaired = [r["repair"] for r in rows if r.get("repair")]
    compared = sum(x["untouched_compared"] for x in repaired)
    identical = sum(x["untouched_identical"] for x in repaired)
    gains = [(x["psnr_to_clean_before"], x["psnr_to_clean_after"]) for x in repaired if "psnr_to_clean_after" in x]
    offsets = [(r["truth"][0]["offset_ms"], r["repair"]["offset_seconds"] * 1000) for r in rows
               if r.get("repair") and r["repair"].get("offset_seconds") is not None and r["truth"]]
    return {
        "data": "SYNTHETIC self-generated clips with injected defects. Not real AI video.",
        "cases": len(rows),
        "reported": {"precision": rate(t["tp_all"], t["tp_all"] + t["fp_all"]),
                     "precision_ci95": wilson(t["tp_all"], t["tp_all"] + t["fp_all"]),
                     "recall": rate(t["labels_found"], t["labels"]),
                     "recall_ci95": wilson(t["labels_found"], t["labels"]),
                     "tp": t["tp_all"], "fp": t["fp_all"], "labels": t["labels"], "labels_found": t["labels_found"]},
        "safe_to_fix": {"precision": rate(t["tp_safe"], t["tp_safe"] + t["fp_safe"]),
                        "precision_ci95": wilson(t["tp_safe"], t["tp_safe"] + t["fp_safe"]),
                        "recall": rate(t["labels_found_safe"], t["labels"]),
                        "recall_ci95": wilson(t["labels_found_safe"], t["labels"]),
                        "tp": t["tp_safe"], "fp": t["fp_safe"], "labels_found": t["labels_found_safe"]},
        "clean_controls": {"clips": len(clean), "clips_with_any_finding": sum(1 for r in clean if r["findings"]),
                           "clips_with_safe_finding": sum(1 for r in clean if r["fp_safe"] > 0),
                           "false_findings": sum(r["fp_all"] for r in clean)},
        "hard_negatives": {"clips": len(hard), "clips_flagged_for_confirmation": sum(1 for r in hard if r["fp_all"] > 0),
                           "clips_auto_fixable_critical": sum(1 for r in hard if r["fp_safe"] > 0),
                           "critical_case_ids": [r["id"] for r in hard if r["fp_safe"] > 0]},
        "preservation": {"untouched_frames_compared": compared, "untouched_frames_identical": identical,
                         "rate": rate(identical, compared), "scope": "lossless master vs decoded input, outside repaired ranges"},
        "repair": {"clips_repaired": len(repaired),
                   "clips_with_reverted_repair": sum(1 for x in repaired if "reverted" in x["outcomes"]),
                   "frame_repairs_scored": len(gains),
                   "frame_repairs_closer_to_clean": sum(1 for a, b in gains if b > a),
                   "median_psnr_to_clean_before": round(float(np.median([a for a, _ in gains])), 2) if gains else None,
                   "median_psnr_to_clean_after": round(float(np.median([b for _, b in gains])), 2) if gains else None,
                   "audio_repairs": len(offsets),
                   "audio_max_abs_error_ms": round(max(abs(a - b) for a, b in offsets), 1) if offsets else None},
        "by_defect": {k: {**dict(v), "reported_recall": rate(v["labels_found"], v["labels"]),
                          "safe_recall": rate(v["labels_found_safe"], v["labels"]),
                          "reported_precision": rate(v["tp_all"], v["tp_all"] + v["fp_all"])}
                      for k, v in sorted(per.items())},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--split", choices=sorted(SPLIT_SEEDS), required=True)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--work", default=str(ROOT / ".local-evals"))
    ap.add_argument("--results", default=str(ROOT / ".local-evals" / "results"))
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    cases = build_cases(args.split)
    if args.limit:
        cases = cases[:: max(1, len(cases) // args.limit)]
    results = Path(args.results)
    results.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(args.workers) as pool:
        rows = list(pool.map(run_case, cases, [args.work] * len(cases)))
    rows.sort(key=lambda r: r["id"])
    with open(results / f"{args.split}_judgments.jsonl", "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    summary = aggregate(rows)
    ffmpeg = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True).stdout.splitlines()[0]
    summary["run"] = {"split": args.split, "tool_version": __version__, "python": platform.python_version(),
                      "numpy": np.__version__, "ffmpeg": ffmpeg, "platform": platform.platform(),
                      "clip": f"{synth.W}x{synth.H} {synth.FPS}fps {synth.SECONDS}s H.264 CRF18"}
    (results / f"{args.split}_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("reported", "safe_to_fix", "clean_controls", "hard_negatives",
                                                "preservation", "repair")}, indent=1))
    for k, v in summary["by_defect"].items():
        print(k, "recall", v["reported_recall"], "safe", v["safe_recall"], "prec", v["reported_precision"], "repaired", v.get("repaired", 0))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
