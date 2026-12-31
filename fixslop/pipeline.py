"""Diagnose and fix orchestration, including post-repair verification and rollback."""

from __future__ import annotations

import hashlib
import json
import math
import tempfile
from collections.abc import Iterator
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from . import __version__, watermark
from .detect import AUTO_CONFIDENCE, Finding, Signals, compute_signals, diagnose_frames, update_signals
from .media import (FrameStore, MediaError, VideoInfo, _run, analysis_size, cfr_hint, probe, read_audio, sha256_file,
                    split_planes, stream_frames, write_outputs)
from .repair import ALL_METHODS, FRAME_METHODS, RepairResult, apply_frame_repair, cut_audio, shift_audio

SCHEMA = "fixslop.report/v1"
AUDIT_SCHEMA = "fixslop.audit/v1"


def _load_audio(path: Path, info: VideoInfo) -> np.ndarray | None:
    if not info.has_audio:
        return None
    return read_audio(path, int(info.sample_rate), int(info.channels))


def _expected(info: VideoInfo) -> int:
    return math.ceil(info.duration * info.fps_float) + 2


def _finding_dict(f: Finding, info: VideoInfo) -> dict:
    return {
        "id": f.id,
        "defect": f.defect,
        "start_frame": f.start,
        "end_frame": f.end,
        "start_seconds": info.seconds_at(f.start),
        "end_seconds": info.seconds_at(f.end),
        "confidence": f.confidence,
        "status": "safe_to_fix" if f.auto_ok and not info.variable_frame_rate else "needs_confirmation",
        "proposed_repair": f.method,
        "repair_level": f.level,
        "alternatives": f.alternatives,
        "estimated_credits": 0,
        "evidence": f.evidence,
        "params": f.params,
    }


def _finding_from(d: dict) -> Finding:
    return Finding(d["defect"], d["start_frame"], d["end_frame"], d["confidence"], d.get("evidence", {}),
                   d["proposed_repair"], d["repair_level"], d.get("alternatives", []), d.get("params", {}), d["id"])


def diagnose(input_path: str | Path, out_dir: str | Path | None = None, scan_json: str | Path | None = None,
             max_height: int | None = 1080) -> dict:
    """Technical defect report. Videos taller than max_height are analysed on a scaled copy (same frame
    numbers). With scan_json, the shot cuts found by `scan` are reused so both reports agree."""
    path = Path(input_path)
    info = probe(path)
    known = None
    if scan_json:
        shots_in = json.loads(Path(scan_json).read_text(encoding="utf-8"))["shots"]
        known = [s["start_frame"] for s in shots_in[1:]]
    size = analysis_size(info, max_height)
    sig = compute_signals((split_planes(f, *size) for f in stream_frames(path, size, info)), _expected(info))
    count = sig.n
    findings, shots = diagnose_frames(sig, _load_audio(path, info), info.sample_rate, info.fps_float, known_cuts=known)
    rows = [_finding_dict(f, info) for f in findings]
    safe = sum(row["status"] == "safe_to_fix" for row in rows)
    report = {
        "schema": SCHEMA,
        "tool_version": __version__,
        "generator": watermark.GENERATOR,
        "input": {"name": path.name, "sha256": sha256_file(path), "frames": count, "fps": info.fps_float,
                  "width": info.width, "height": info.height, "has_audio": info.has_audio},
        "warnings": _warnings(info),
        "shots": [{"start_frame": s, "end_frame": e} for s, e in shots],
        "policy": {"auto_fix_min_confidence": AUTO_CONFIDENCE,
                   "default_mode": "diagnose_only", "paid_models_called": False},
        "findings": rows,
        "summary": {
            "total": len(findings),
            "safe_to_fix": safe,
            "needs_confirmation": len(rows) - safe,
            "estimated_credits": 0,
        },
    }
    if out_dir is not None:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        (out / "report.md").write_text(f"{watermark.md_head()}\n\n{render_report_md(report)}\n{watermark.md_footer()}\n",
                                       encoding="utf-8")
    return report


def _warnings(info: VideoInfo) -> list[str]:
    out = []
    if info.variable_frame_rate:
        out.append(f"variable frame rate: diagnosis is approximate and fix is refused; {cfr_hint('<video>', info)}")
    if info.pix_fmt != "yuv420p":
        out.append(f"source is {info.pix_fmt}; analysis and repair run in 8-bit yuv420p")
    return out


def render_report_md(report: dict) -> str:
    lines = [f"# FixSlop diagnosis: {report['input']['name']}", "",
             f"{report['summary']['total']} finding(s), {report['summary']['safe_to_fix']} safe to fix, "
             f"{report['summary']['needs_confirmation']} need confirmation. Estimated credits: 0.", ""]
    if report["findings"]:
        lines += ["| ID | Defect | Time (s) | Frames | Confidence | Status | Proposed repair | Level | Credits |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for f in report["findings"]:
            lines.append(f"| {f['id']} | {f['defect']} | {f['start_seconds']:.3f}-{f['end_seconds']:.3f} | "
                         f"{f['start_frame']}-{f['end_frame']} | {f['confidence']:.2f} | {f['status']} | "
                         f"{f['proposed_repair']} | {f['repair_level']} | 0 |")
    else:
        lines.append("No defects met the reporting threshold. This does not prove the video is clean.")
    lines += ["", "Detectors cover flicker, flashes, color jumps, glitch frames, repeated frames and constant "
              "A/V offset only. For hands, faces and text run `fixslop look`; physics and continuity are checked by eye.", ""]
    return "\n".join(lines)


def _select(report: dict, approve: list[str], approve_safe: bool) -> tuple[list[dict], list[dict]]:
    by_id = {f["id"]: f for f in report["findings"]}
    unknown = [i for i in approve if i not in by_id]
    if unknown:
        raise ValueError(f"unknown finding id(s): {', '.join(unknown)}")
    chosen = {i for i in approve}
    if approve_safe:
        chosen |= {f["id"] for f in report["findings"] if f["status"] == "safe_to_fix"}
    return ([f for f in report["findings"] if f["id"] in chosen],
            [f for f in report["findings"] if f["id"] not in chosen])


def _overlaps(f: Finding, a: int, b: int) -> bool:
    return f.start < b and a < f.end


def _plane_means(store: FrameStore, i: int) -> np.ndarray:
    return np.array([store.y(i).mean(), store.u(i).mean(), store.v(i).mean()], dtype=np.float64)


def _metric(store: FrameStore, a: int, b: int, defect: str = "") -> float:
    """Defect-specific badness over the range; lower is better."""
    if defect == "color_jump":
        steps = []
        if a >= 1:
            steps.append(float(np.abs(_plane_means(store, a) - _plane_means(store, a - 1)).sum()))
        if b < store.count:
            steps.append(float(np.abs(_plane_means(store, b) - _plane_means(store, b - 1)).sum()))
        return round(max(steps), 4) if steps else 0.0
    if defect in ("flicker", "flash"):
        ids = range(max(1, a), min(store.count, b + 1))
        vals = [abs(float(store.y(i).mean()) - float(store.y(i - 1).mean())) for i in ids]
        return round(float(np.mean(vals)), 4) if vals else 0.0
    lo, hi = max(1, a), min(store.count - 1, b + 1)
    vals = []
    for i in range(lo, hi):
        prev = store.y(i - 1).astype(np.float32)
        cur = store.y(i).astype(np.float32)
        nxt = store.y(i + 1).astype(np.float32)
        vals.append(float(np.abs(cur - (prev + nxt) / 2).mean()))
    return round(float(np.mean(vals)), 4) if vals else 0.0


def _reach(f: Finding) -> int:
    return max(16, f.end - f.start)  # retime_bridge re-spaces up to max(span, 6) frames on each side


def _frames_needed(approved: list[dict], methods: dict[str, str], count: int) -> set[int]:
    """Every frame the approved repairs, their checks and the comparison picture look at."""
    ids: set[int] = set()
    for item in approved:
        f = _finding_from(item)
        if methods.get(f.id, f.method) in FRAME_METHODS:
            ids.update(range(f.start - _reach(f), f.end + _reach(f)))
        else:
            ids.update((f.start - 1, f.start, f.end))
        ids.add(min(f.start, count - 1))
    return {i for i in ids if 0 <= i < count}


def fix(input_path: str | Path, report: dict, out_dir: str | Path, approve: list[str] | None = None,
        approve_safe: bool = False, methods: dict[str, str] | None = None) -> dict:
    path = Path(input_path)
    digest = sha256_file(path)
    if digest != report["input"]["sha256"]:
        raise ValueError("report does not match this input file (sha256 differs); run diagnose again")
    approved, skipped = _select(report, approve or [], approve_safe)
    if not approved:
        raise ValueError("nothing approved: pass finding ids or --approve-safe")
    methods = methods or {}
    for key, value in methods.items():
        if value not in ALL_METHODS:
            raise ValueError(f"unknown repair method for {key}: {value}")
    info = probe(path)
    if info.variable_frame_rate:
        raise ValueError(f"variable frame rate input; {cfr_hint(path, info)}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    # ignore_cleanup_errors: Windows cannot delete a file a memory map still holds
    with tempfile.TemporaryDirectory(prefix="fixslop-", ignore_cleanup_errors=True) as tmp_name:
        size = (info.width, info.height)
        needed = _frames_needed(approved, methods, report["input"]["frames"])
        original, work = (FrameStore(Path(tmp_name) / name, *size, report["input"]["frames"], needed)
                          for name in ("original.yuv", "work.yuv"))
        hashes: list[bytes] = []

        def read_input() -> Iterator[tuple]:
            for i, frame in enumerate(stream_frames(path, size, info)):
                hashes.append(_frame_hash(frame))
                if i in original:
                    original.put(i, frame)
                    work.put(i, frame)
                yield split_planes(frame, *size)
        sig = compute_signals(read_input(), _expected(info))
        if sig.n != original.count:
            raise MediaError(f"decoded {sig.n} frames but the report has {original.count}; run diagnose again")
        audio = _load_audio(path, info)
        shots = [(s["start_frame"], s["end_frame"]) for s in report["shots"]]
        records = _apply_and_verify(work, sig, approved, methods, shots, audio, info)
        removed = sorted({i for r in records if r["outcome"] == "fixed" for i in r["removed_frames"]})
        touched = {i for r in records if r["outcome"] == "fixed" for i in r["touched_frames"]}
        gone = set(removed)
        order = [i for i in range(work.count) if i not in gone]
        repaired = (work.raw(i) if i in touched else frame
                    for i, frame in enumerate(stream_frames(path, size, info)) if i not in gone)
        new_audio = None
        offset = next((r for r in records if r["outcome"] == "fixed" and r["method"] == "audio_shift"), None)
        if audio is not None and (offset or removed):
            new_audio = audio
            if offset:
                new_audio = shift_audio(new_audio, offset["offset_seconds"], int(info.sample_rate))
            if removed:
                new_audio = cut_audio(new_audio, removed, info)
        master, delivery = out / "repaired_master.mkv", out / "repaired.mp4"
        write_outputs(repaired, info, master, delivery, path, new_audio)
        preservation = _check_preservation(hashes, master, order, touched, info)
        _comparison(original, work, records, out / "comparison.jpg")
        extras_missing = []
        try:  # a convenience for the user: its failure must not lose the audit of a finished repair
            _comparison_video(path, delivery, out / "comparison.mp4", info)
        except MediaError as exc:
            (out / "comparison.mp4").unlink(missing_ok=True)  # no half-written or earlier video left behind
            extras_missing.append(f"comparison.mp4: {exc}")
        count = original.count
        original.close()
        work.close()
    audit = {
        "schema": AUDIT_SCHEMA,
        "tool_version": __version__,
        "input": {"name": path.name, "sha256": digest, "frames": count},
        "outputs": {"repaired": delivery.name, "lossless_master": master.name, "comparison_image": "comparison.jpg",
                    "comparison_video": None if extras_missing else "comparison.mp4", "repaired_sha256": sha256_file(delivery),
                    "master_sha256": sha256_file(master)},
        "credits_spent": 0,
        "paid_models_called": False,
        "repairs": records,
        "not_applied": [{"id": f["id"], "defect": f["defect"], "status": f["status"]} for f in skipped],
        "preservation": preservation,
        "verdict": _verdict(records, preservation),
        **({"not_written": extras_missing} if extras_missing else {}),
    }
    (out / "audit.json").write_text(json.dumps(audit, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return audit


def _verdict(records: list[dict], preservation: dict) -> str:
    if not preservation["all_untouched_identical"]:
        return "failed_preservation"
    if not any(r["outcome"] == "fixed" for r in records):
        return "no_repair_kept"
    return "repaired" if all(r["outcome"] == "fixed" for r in records) else "partially_repaired"


def _apply_and_verify(work: FrameStore, sig: Signals, approved: list[dict], methods: dict[str, str],
                      shots: list[tuple[int, int]], audio: np.ndarray | None, info: VideoInfo) -> list[dict]:
    records: list[dict] = []
    frame_jobs: list[tuple[dict, Finding, str]] = []
    for item in approved:
        f = _finding_from(item)
        method = methods.get(f.id, f.method)
        if method in FRAME_METHODS:
            frame_jobs.append((item, f, method))
        elif method == "audio_shift":
            records.append(_audio_record(f, sig, audio, info))
        elif method == "cut":
            records.append(_cut_record(f, work))
    for item, f, method in sorted(frame_jobs, key=lambda j: j[1].start):
        before = _metric(work, f.start, f.end, f.defect)
        saved = {i: work.raw(i).copy() for i in range(max(0, f.start - _reach(f)), min(work.count, f.end + _reach(f)))}
        result: RepairResult = apply_frame_repair(work, f, method, shots)
        after = _metric(work, f.start, f.end, f.defect)
        update_signals(sig, {i: work.planes(i) for i in result.touched})
        remaining, _ = diagnose_frames(sig, None, None, info.fps_float)
        still = [x.id for x in remaining if x.defect == f.defect and _overlaps(x, f.start, f.end)]
        improved = after < before
        keep = improved and not still and bool(result.touched)
        if not keep:
            for i, frame in saved.items():
                work.put(i, frame)
            update_signals(sig, {i: work.planes(i) for i in result.touched})
        records.append({
            "id": f.id, "defect": f.defect, "method": method,
            "level": 0 if method == "retime_bridge" else 1,
            "outcome": "fixed" if keep else "reverted",
            "touched_frames": result.touched if keep else [],
            "removed_frames": [],
            "start_frame": f.start, "end_frame": f.end,
            "check": {"defect_metric_before": before, "defect_metric_after": after,
                      "defect_still_detected": bool(still)},
            "note": result.note,
        })
    return records


def _cut_record(f: Finding, work: FrameStore) -> dict:
    """A cut is kept only if the frames meeting at the join are closer than the bad edge was."""
    record = {"id": f.id, "defect": f.defect, "method": "cut", "level": 0, "outcome": "reverted",
              "touched_frames": [], "removed_frames": [], "start_frame": f.start, "end_frame": f.end,
              "check": {}, "note": "timeline shortened"}
    if f.start < 1 or f.end >= work.count:
        record["note"] = "cut at clip edge is not supported"
        return record
    left = work.y(f.start - 1).astype(np.float32)
    edge = float(np.abs(work.y(f.start).astype(np.float32) - left).mean())
    join = float(np.abs(work.y(f.end).astype(np.float32) - left).mean())
    record["check"] = {"bad_edge_difference": round(edge, 3), "join_difference": round(join, 3)}
    if join < edge:
        record["outcome"] = "fixed"
        record["removed_frames"] = list(range(f.start, f.end))
    return record


def _audio_record(f: Finding, sig: Signals, audio: np.ndarray | None, info: VideoInfo) -> dict:
    offset = float(f.params.get("offset_seconds", 0.0))
    record = {"id": f.id, "defect": f.defect, "method": "audio_shift", "level": 1, "outcome": "reverted",
              "touched_frames": [], "removed_frames": [], "start_frame": f.start, "end_frame": f.end,
              "offset_seconds": offset, "check": {}, "note": "picture untouched"}
    if audio is None:
        record["note"] = "no audio stream"
        return record
    shifted = shift_audio(audio, offset, int(info.sample_rate))
    remaining, _ = diagnose_frames(sig, shifted, info.sample_rate, info.fps_float)
    still = [x for x in remaining if x.defect == "audio_offset"]
    record["check"] = {"offset_still_detected": bool(still)}
    if not still:
        record["outcome"] = "fixed"
    return record


def _frame_hash(frame: np.ndarray) -> bytes:
    return hashlib.blake2b(frame, digest_size=16).digest()


def _check_preservation(hashes: list[bytes], master: Path, order: list[int], touched: set[int], info: VideoInfo) -> dict:
    """Decode the written master and compare every untouched frame to the decoded input."""
    decoded = [_frame_hash(f) for f in stream_frames(master, (info.width, info.height), info)]
    expected = len(order)
    mismatched, compared = [], 0
    for out_index, src in enumerate(order[: len(decoded)]):
        if src in touched:
            continue
        compared += 1
        if decoded[out_index] != hashes[src]:
            mismatched.append(src)
    return {
        "reference": "decoded input (yuv420p) vs decoded lossless master",
        "output_frames": len(decoded),
        "expected_output_frames": expected,
        "frames_changed_by_repair": len(touched),
        "frames_removed": len(hashes) - expected,
        "untouched_frames_compared": compared,
        "untouched_frames_identical": compared - len(mismatched),
        "all_untouched_identical": not mismatched and len(decoded) == expected,
        "mismatched_frames": mismatched[:20],
        "note": "repaired.mp4 is a lossy H.264 delivery copy; the bit-exact guarantee applies to the lossless master.",
    }


def _comparison(original: FrameStore, work: FrameStore, records: list[dict], dest: Path) -> None:
    rows = [r for r in records if r["outcome"] == "fixed" and r["method"] != "audio_shift"][:4]
    if not rows:
        rows = records[:1]
    thumb_w = 320
    thumb_h = int(round(original.height * thumb_w / original.width))
    label = 22
    sheet = Image.new("RGB", (thumb_w * 2 + 6, (thumb_h + label) * max(len(rows), 1)), (18, 18, 18))
    draw = ImageDraw.Draw(sheet)
    for row, rec in enumerate(rows):
        idx = min(rec["start_frame"], original.count - 1)
        if rec["method"] == "cut":
            idx = max(0, idx - 1)
        y0 = row * (thumb_h + label)
        for col, store in enumerate((original, work)):
            image = Image.fromarray(store.rgb(idx)).resize((thumb_w, thumb_h), Image.Resampling.BILINEAR)
            sheet.paste(image, (col * (thumb_w + 6), y0 + label))
            tag = "before" if col == 0 else f"after ({rec['outcome']})"
            draw.text((col * (thumb_w + 6) + 4, y0 + 5), f"{rec['id']} {rec['defect']} f{idx} {tag}", fill=(235, 235, 235))
    sheet.save(dest, quality=90)


def _comparison_video(source: Path, repaired: Path, dest: Path, info: VideoInfo) -> None:
    width = info.width - info.width % 2
    height = info.height - info.height % 2
    graph = (f"[0:v]scale={width}:{height},setsar=1[l];[1:v]scale={width}:{height},setsar=1[r];"
             "[l][r]hstack=inputs=2:shortest=1[v]")
    _run(["ffmpeg", "-v", "error", "-y", "-i", str(source), "-i", str(repaired), "-filter_complex", graph,
          "-map", "[v]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", str(dest)])
