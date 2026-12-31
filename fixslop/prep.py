"""One command for the free machine pass: scan, then diagnose, look and listen at the same time, and one index of
every lead they found, so the agent reads text first and opens images only where they point.

Seams first: AI videos are usually several generated clips joined together, and a join the cut detector missed is
where characters, clothes and products change. Each possible missed cut is listed as a seam to check across.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .timeline import cost_line, scan

PREP_SCHEMA = "fixslop.prep/v1"


def _listen_available() -> bool:
    from .listen import _qwen_cmd, _whisper_available
    return bool(_qwen_cmd()) or _whisper_available()


def _look_available() -> bool:
    from .look import resolve_backend
    if resolve_backend() == "vision":
        return True
    from .portable_look import missing_packages
    return not missing_packages()


def prep(input_path: str | Path, out_dir: str | Path, context: str = "", roi: list[float] | None = None) -> dict:
    src, out = Path(input_path), Path(out_dir)
    s = scan(src, out, roi=roi)
    scan_json = out / "scan.json"
    jobs, skipped = {}, {}

    def run_diagnose():
        from .pipeline import diagnose
        return diagnose(src, out / "tech", scan_json=scan_json)

    do_look = _look_available()
    do_listen = s["input"]["has_audio"] and _listen_available()
    if not do_look:
        skipped["look"] = "no text / hand / face backend on this machine (see SKILL.md)"
    if not do_listen:
        skipped["listen"] = "no audio track" if not s["input"]["has_audio"] else "no speech recogniser installed"

    def run_look_listen():
        # listen compares speech with on-screen text, so it runs after look; both overlap with diagnose
        from .listen import listen
        from .look import look
        got = {}
        if do_look:
            try:
                got["look"] = look(src, out / "look", scan_json)
                failed = got["look"].get("failed_frames", [])
                if failed:
                    got["look_error"] = (f"{len(failed)} sampled frames failed, first failure at "
                                         f"f{failed[0]['frame']} ({failed[0]['error']})")
            except Exception as exc:  # noqa: BLE001
                got["look_error"] = f"{type(exc).__name__}: {exc}"
        if do_listen:
            try:
                got["listen"] = listen(src, out, scan_json=scan_json, context=context,
                                       look_json=out / "look" / "look.json" if "look" in got else None)
            except Exception as exc:  # noqa: BLE001
                got["listen_error"] = f"{type(exc).__name__}: {exc}"
        return got

    results, errors = {}, {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs["diagnose"] = pool.submit(run_diagnose)
        jobs["look_listen"] = pool.submit(run_look_listen)
        for k, f in jobs.items():
            try:
                r = f.result()
            except Exception as exc:  # noqa: BLE001  one tool failing must not hide the others' leads
                errors[k] = f"{type(exc).__name__}: {exc}"
                continue
            if k == "look_listen":
                for tool in ("look", "listen"):
                    if f"{tool}_error" in r:
                        errors[tool] = r.pop(f"{tool}_error")
                results.update(r)
            else:
                results[k] = r
    lk = results.get("look") or {}
    ls = results.get("listen") or {}
    dg = results.get("diagnose") or {}
    leads = {
        "seams": s.get("possible_missed_cuts", []),
        "short_shots": [{"shot": x["id"], "frame": x["start_frame"], "kind": x["short_kind"]}
                        for x in s["shots"] if x.get("short_kind")],
        "tech": [{"id": f["id"], "defect": f["defect"], "frames": [f["start_frame"], f["end_frame"]]}
                 for f in dg.get("findings", [])],
        "caption_cut_issues": lk.get("caption_cut_issues", []),
        "interaction_windows": lk.get("interaction_windows", []),
        "subtitle_check": ls.get("subtitle_check", []),
        "warnings": s.get("warnings", []),
    }
    subjects = {}
    for kind in ("hands", "faces"):
        for d in lk.get(kind, []):
            subjects.setdefault(d["shot"], set()).add(kind)
    for t in lk.get("text", []):
        for shot in s["shots"]:
            if t["first_frame"] <= shot["end_frame"] and t["last_frame"] >= shot["start_frame"]:
                subjects.setdefault(shot["id"], set()).add("text")
    shot_ids = [x["id"] for x in s["shots"]]
    incomplete = lk.get("shots_incomplete", []) if lk else shot_ids
    cost = {**s.get("image_cost", {}), **{f"look_{k}": v for k, v in (lk.get("image_cost") or {}).items()}}
    report = {
        "schema": PREP_SCHEMA, "input": str(src), "seconds": s["input"]["seconds"], "shots": len(s["shots"]),
        "variable_frame_rate": s["input"].get("variable_frame_rate", False),
        "ran": sorted(results), "skipped": skipped, "errors": errors,
        "speech": bool(ls.get("segments")) if ls or not s["input"]["has_audio"] else None,
        "shot_subjects": {k: sorted(v) for k, v in subjects.items()},
        "shots_incomplete": incomplete,
        "shots_without_detected_subjects": [k for k in shot_ids if k not in subjects and k not in incomplete],
        "leads": leads, "image_cost": cost,
        "files": {"scan": "scan.json", "tech": "tech/report.json" if "diagnose" in results else None,
                  "look": "look/look.json" if lk else None, "transcript": "transcript.json" if ls else None},
    }
    (out / "prep.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    report["cost_line"] = cost_line(cost)
    return report
