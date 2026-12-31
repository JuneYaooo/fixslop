"""Command line entry. Diagnose-only unless `fix` is called with explicit approval."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .media import MediaError
from .pipeline import diagnose, fix, render_report_md
from .providers import DryRunProvider, EditRequest
from .timeline import check, compare_sheet, cost_line, frames_sheet, parse_at, render, scan, suggest_swaps, verify


def _parse_methods(values: list[str]) -> dict[str, str]:
    out = {}
    for value in values:
        if "=" not in value:
            raise ValueError(f"--method expects ID=method, got {value}")
        key, method = value.split("=", 1)
        out[key.strip()] = method.strip()
    return out


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fixslop", description="Find and fix broken shots in AI video. Free fixes first.")
    parser.add_argument("--version", action="version", version=f"fixslop {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    d = sub.add_parser("diagnose", help="write a defect report; never changes the video")
    d.add_argument("input")
    d.add_argument("-o", "--out", default="fixslop-out")
    d.add_argument("--json", action="store_true", help="print the report JSON")
    d.add_argument("--scan", help="scan.json from `fixslop scan`: reuse its shot cuts")

    f = sub.add_parser("fix", help="apply approved repairs, verify them, write an audit")
    f.add_argument("input")
    f.add_argument("--report", required=True)
    f.add_argument("-o", "--out", default="fixslop-out")
    f.add_argument("--approve", default="", help="comma-separated finding ids, e.g. F001,F003")
    f.add_argument("--approve-safe", action="store_true", help="approve findings marked safe_to_fix only")
    f.add_argument("--method", action="append", default=[], help="override a repair, e.g. F002=cut")

    s = sub.add_parser("scan", help="shots, contact sheets and audio marks for visual review; read-only")
    s.add_argument("input")
    s.add_argument("-o", "--out", default="fixslop-out")
    s.add_argument("--threshold", type=float, default=6.0, help="shot-cut sensitivity (lower finds more cuts)")
    s.add_argument("--every", type=float, default=1.0, help="seconds between frames on each shot sheet")
    s.add_argument("--add-cuts", default="", help="extra cut frames the detector missed, e.g. 44,114,177")
    s.add_argument("--roi", help="x,y,w,h fractions of the panel to inspect on split-screen / comparison videos")

    fr = sub.add_parser("frames", help="contact sheet of a frame range with frame numbers; read-only")
    fr.add_argument("input")
    fr.add_argument("--range", required=True, help="first-last frame, e.g. 288-307")
    fr.add_argument("--step", type=int, default=1)
    fr.add_argument("--box", help="zoom into x,y,w,h (fractions of the frame), e.g. 0.3,0.5,0.2,0.2")
    fr.add_argument("--width", type=int, default=480, help="tile width in pixels")
    fr.add_argument("--cols", type=int, default=6)
    fr.add_argument("-o", "--out", required=True, help="output .jpg")

    cp = sub.add_parser("compare", help="same-scale side-by-side crops from different frames (continuity evidence); read-only")
    cp.add_argument("input")
    cp.add_argument("--at", action="append", required=True,
                    help="frame[:x,y,w,h][=label], repeat for each crop, e.g. --at 120:0.3,0.2,0.2,0.4=S003")
    cp.add_argument("--height", type=int, default=480, help="every crop is scaled to this height")
    cp.add_argument("--cols", type=int, default=4)
    cp.add_argument("-o", "--out", required=True, help="output .jpg")

    li = sub.add_parser("listen", help="transcribe speech (your own Qwen3-ASR or Whisper install) and compare it with on-screen subtitles; read-only")
    li.add_argument("input")
    li.add_argument("-o", "--out", required=True)
    li.add_argument("--model", default="base", help="Whisper model name, e.g. base, small, medium")
    li.add_argument("--language", help="e.g. zh, en; omit to auto-detect")
    li.add_argument("--scan", help="scan.json: tag each line with its shots")
    li.add_argument("--engine", default="auto", choices=["auto", "qwen", "whisper"],
                    help="auto = Qwen3-ASR (mlx-qwen3-asr) if installed, else Whisper")
    li.add_argument("--look", help="look.json from `fixslop look`: compare each line with on-screen subtitles")
    li.add_argument("--context", default="", help="names and terms to bias recognition (Qwen only), e.g. '小美 三周年'")

    pr = sub.add_parser("prep", help="free machine pass in one go: scan, then diagnose, look and listen in parallel, "
                                     "and one index of every lead; read-only")
    pr.add_argument("input")
    pr.add_argument("-o", "--out", required=True)
    pr.add_argument("--context", default="", help="names and terms for speech recognition")
    pr.add_argument("--roi", help="x,y,w,h fractions of the panel to inspect on split-screen videos")

    he = sub.add_parser("hear", help="watch and listen with your own video+audio model (Gemini-class) for lip sync, "
                                     "voice and sound problems; estimates and sends nothing unless --yes")
    he.add_argument("input")
    he.add_argument("-o", "--out", required=True)
    he.add_argument("--scan", help="scan.json: tell the model where the cuts are")
    he.add_argument("--transcript", help="transcript.json from `fixslop listen`")
    he.add_argument("--type", default="unknown", help="video type, e.g. drama, talking, ecommerce")
    he.add_argument("--range", help="seconds a-b to check instead of the whole video")
    he.add_argument("--fps", type=float, help="frames a second the model samples (default by length: 4, 2 or 1)")
    he.add_argument("--detail", default="low", choices=["low", "default"], help="media resolution per frame")
    he.add_argument("--model", help="model name (default $FIXSLOP_AV_MODEL)")
    he.add_argument("--yes", action="store_true", help="really send the clip (the user approved; it leaves the machine)")

    lk = sub.add_parser("look", help="on-screen text, captions crossing cuts, hand and face galleries; read-only")
    lk.add_argument("input")
    lk.add_argument("-o", "--out", required=True)
    lk.add_argument("--scan", help="scan.json: reuse its shots (and --roi if set)")
    lk.add_argument("--every", type=float, default=0.5, help="seconds between sampled frames")
    lk.add_argument("--roi", help="x,y,w,h fractions of the panel to inspect (defaults to scan.json roi if set)")
    lk.add_argument("--languages", default="auto",
                    help="OCR languages for Apple Vision, first one matters most (auto: Japanese or Korean if "
                         "kana or hangul show up, else zh-Hans,en-US). The portable OCR reads Chinese and English only")
    lk.add_argument("--backend", choices=["auto", "vision", "portable"],
                    help="detectors: vision = Apple Vision (macOS), portable = open models from "
                         "pip install 'fixslop[look]' (any OS); default FIXSLOP_LOOK_BACKEND or auto "
                         "(Vision on macOS when swiftc works, else portable)")

    ck = sub.add_parser("check", help="dry run of edits.json: what render would do; writes nothing")
    ck.add_argument("edits")
    ck.add_argument("--json", action="store_true")

    pt = sub.add_parser("patch", help="build tracked clone patches and a masked edits.json from original pixels")
    pt.add_argument("input")
    pt.add_argument("--plan", required=True, help="JSON with target keys and auto, offset or donor")
    pt.add_argument("-o", "--out", required=True, help="new candidate directory")

    fw = sub.add_parser("follow", help="infer missing patch or warp keys from real motion, without editing")
    fw.add_argument("input")
    fw.add_argument("--plan", required=True, help="sparse patch or warp JSON")
    fw.add_argument("--scan", help="reuse shot boundaries and potential cuts from this input's scan.json")
    fw.add_argument("--only", type=int, help="track or layer index (zero-based)")
    fw.add_argument("--range", help="start-end between existing keys, inclusive")
    fw.add_argument("--radius", type=int, default=48, help="max deviation from linear guide, 1-96 pixels")
    fw.add_argument("-o", "--out", required=True, help="new review directory")

    wp = sub.add_parser("warp", help="fit original pixels to animated control meshes and build a masked edits.json")
    wp.add_argument("input")
    wp.add_argument("--plan", required=True, help="JSON with source grids and destination keyframes")
    wp.add_argument("-o", "--out", required=True, help="new candidate directory")

    st = sub.add_parser("stretch", help="make source frames A-B into exactly M frames (slow-mo / fill), for a file segment")
    st.add_argument("input")
    st.add_argument("--range", required=True, help="source frames A-B")
    st.add_argument("--frames", type=int, required=True, help="output frame count M")
    st.add_argument("--method", default="auto", choices=["auto", "rife", "blend", "repeat"],
                    help="auto = RIFE if installed, else ffmpeg motion blend")
    st.add_argument("--bridge", action="store_true",
                    help="morph straight from frame A to frame B, dropping the frames between (seams, bad gestures)")
    st.add_argument("-o", "--out", required=True, help="output .mkv")

    mk = sub.add_parser("mask", help="track an object through frames A-B with SAM 2.1 and write a mask clip for a masked repair")
    mk.add_argument("input")
    mk.add_argument("--range", required=True, help="source frames A-B")
    mk.add_argument("--seed", type=int, help="frame where the prompt is given (default A); tracks both ways")
    mk.add_argument("--box", help="x,y,w,h fractions around the object on the seed frame")
    mk.add_argument("--points", help="x:y,x:y fractions on the object on the seed frame")
    mk.add_argument("--hand", action="store_true", help="seed from detected hand joints (nearest --box if given)")
    mk.add_argument("--backend", choices=["auto", "vision", "portable"],
                    help="hand detector for --hand, as in `look` (default: FIXSLOP_LOOK_BACKEND or auto)")
    mk.add_argument("--grow", type=int, default=12, help="pixels to grow the mask by (full resolution)")
    mk.add_argument("--feather", type=int, default=4, help="soft edge width in pixels")
    mk.add_argument("--keep-all", action="store_true", help="keep every part SAM marks, not only the part connected to the seed")
    mk.add_argument("--model", default="facebook/sam2.1-hiera-tiny")
    mk.add_argument("--device", default="auto", help="auto (Apple GPU or CUDA when available), mps, cuda or cpu")
    mk.add_argument("-o", "--out", required=True)

    rg = sub.add_parser("regen", help="generative repair of a few seconds with your own edit tool or service: "
                                      "prepares the job, quotes through your adapter, runs only with --yes")
    rg.add_argument("input")
    rg.add_argument("--range", required=True, help="problem frames A-B (whole seconds around it are cut)")
    rg.add_argument("--prompt", default="", help="what to change, and that everything else stays the same")
    rg.add_argument("--image", action="append", default=[], help="reference image, e.g. the correct prop (repeat)")
    rg.add_argument("--crop", help="x,y,w,h fractions (16:9 or 9:16): send only this part, e.g. to keep faces out")
    rg.add_argument("--resolution", default="1080p", help="resolution hint passed to your adapter")
    rg.add_argument("--max-s", type=int, default=10, help="longest segment your tool accepts, seconds")
    rg.add_argument("--min-s", type=int, default=1, help="shortest segment your tool accepts, seconds")
    rg.add_argument("--option", action="append", default=[], help="key=value passed to your adapter in job.json")
    rg.add_argument("--adapter", help="your adapter command (default: $FIXSLOP_REGEN_CMD); see references/repairs.md")
    rg.add_argument("--yes", action="store_true", help="really run the paid call (the user approved this quote)")
    rg.add_argument("--import", dest="import_file", help="a clip your own tool generated from job.json: conform it")
    rg.add_argument("-o", "--out", required=True)

    bl = sub.add_parser("blind", help="blind review sheet: original and repair as rows X/Y in random order, key kept apart")
    bl.add_argument("original")
    bl.add_argument("repaired")
    bl.add_argument("--frames", required=True, help="frame numbers, e.g. 438,450,470 or 430-470:5")
    bl.add_argument("--repaired-frames", help="frame numbers in the repaired file if its timing differs (after cuts)")
    bl.add_argument("--box", help="x,y,w,h fractions to zoom in")
    bl.add_argument("--width", type=int, default=300)
    bl.add_argument("-o", "--out", required=True, help="sheet .jpg (the key goes to .keys/<sheet>.key.json beside it)")

    rp = sub.add_parser("report", help="local report from problems.json (report.html, report.md + report_files/); read-only")
    rp.add_argument("problems", help="problems.json written during locating")
    rp.add_argument("--scan", help="scan.json (default: next to problems.json)")
    rp.add_argument("--lang", choices=["zh", "en"], help="page labels; default: problems.json lang, else zh")
    rp.add_argument("-o", "--out", help="default: report.html next to problems.json; report.md is written beside it")
    ac = sub.add_parser("accept", help="acceptance report after a repair: before/after, verify's checks, blind review (acceptance.html, acceptance.md); read-only")
    ac.add_argument("accept", help="accept.json: the repairs delivered, each with its blind-review answer")
    ac.add_argument("--lang", choices=["zh", "en"], help="page labels; default: problems.json lang")
    ac.add_argument("-o", "--out", help="default: acceptance.html next to accept.json; acceptance.md is written beside it")
    wmk = sub.add_parser("watermark", help="read back the visible and hidden JuneYaooo/fixslop marks in report files and images; read-only")
    wmk.add_argument("files", nargs="+")
    gt = sub.add_parser("gate", help="check each finding in problems.json against the four-part gate; read-only unless --apply")
    gt.add_argument("problems", help="problems.json")
    gt.add_argument("--apply", action="store_true", help="move failing findings into suspicions (keeps id, note, planned_severity)")
    gt.add_argument("--lang", choices=["zh", "en"], help="language of the reasons; default: problems.json lang")

    m = sub.add_parser("match", help="rank same-length source ranges that join smoothly around a bad range")
    m.add_argument("input")
    m.add_argument("--covers", required=True, help="bad range to replace, e.g. 196-247")
    m.add_argument("--within", required=True, help="where to look, usually the shot, e.g. 0-305")
    m.add_argument("--avoid", action="append", default=[], help="other bad ranges to skip, e.g. 352-403")

    r = sub.add_parser("render", help="assemble the timeline in edits.json into a lossless master")
    r.add_argument("edits")
    r.add_argument("--keep-work", action="store_true")

    v = sub.add_parser("verify", help="prove kept frames, protected regions and kept audio are unchanged")
    v.add_argument("edits")

    p = sub.add_parser("preview-provider", help="show the future local-edit cost preview (no live calls)")
    p.add_argument("--report", required=True)
    p.add_argument("--id", required=True)
    return parser


def _dropped_note(d: dict) -> str:
    if d.get("silent"):
        return f"{d['words']!r} by word times, but the cut audio is silence (ok) - from {d['line']!r}"
    if d.get("between_words"):
        return f"falls between words inside {d['line']!r} - the line will skip"
    return f"{d['words']!r} from {d['line']!r}" + ("" if d["whole_line"] else "  <- PART of a line")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "diagnose":
            report = diagnose(args.input, args.out, scan_json=args.scan)
            if args.json:
                print(json.dumps(report, indent=2, ensure_ascii=False))
            else:
                print(render_report_md(report))
                print(f"Report: {Path(args.out) / 'report.json'}")
            return 0
        if args.command == "scan":
            extra = [int(x) for x in args.add_cuts.split(",") if x.strip()]
            roi = [float(v) for v in args.roi.split(",")] if args.roi else None
            rep = scan(args.input, args.out, args.threshold, every=args.every, add_cuts=extra, roi=roi)
            info = rep["input"]
            print(f"{info['frames']} frames, {info['seconds']}s, {len(rep['shots'])} shots"
                  + (f" (roi {rep['roi']})" if rep.get("roi") else ""))
            for w in rep["warnings"]:
                print(f"warning: {w}")
            peaks = [f"{s['id']}: {','.join(map(str, s['motion_peaks']))}"
                     for s in rep["shots"] if s.get("motion_peaks")]
            if peaks:
                print(f"Motion peaks (* on sheets): {'; '.join(peaks)}")
            print(f"Overview: {', '.join(str(Path(args.out) / x) for x in rep['overview'])}")
            if rep["cut_sheets"]:
                print(f"Cut sheets: {', '.join(str(Path(args.out) / x) for x in rep['cut_sheets'])}")
            if rep.get("audio_sheet"):
                print(f"Audio: {Path(args.out) / rep['audio_sheet']}")
            if rep.get("timeline_sheets"):
                print(f"Timeline: {', '.join(str(Path(args.out) / x) for x in rep['timeline_sheets'])}")
            print(f"Shot sheets: {Path(args.out) / 'shots'}  Detail frames: {Path(args.out) / 'detail'}")
            print(cost_line(rep["image_cost"]))
            print(f"Scan: {Path(args.out) / 'scan.json'}")
            return 0
        if args.command == "gate":
            from .gate import gate_file
            moved = gate_file(args.problems, "en")  # the terminal speaks English; the file keeps its own lang
            if args.apply:
                gate_file(args.problems, args.lang, write=True)
            for pid, reasons in moved:
                print(f"{pid}: not a problem yet -> " + "; ".join(reasons))
            if moved and args.apply:
                print(f"{len(moved)} finding(s) moved to suspicions in {args.problems}")
                return 0
            print(f"{len(moved)} finding(s) fail the gate (add --apply to move them to suspicions)" if moved
                  else "every finding passes the gate")
            return 1 if moved else 0
        if args.command == "watermark":
            from .watermark import check as wm_check
            found = 0
            for f in args.files:
                r = wm_check(f)
                found += bool(r["marks"])
                print(f"{f}: " + ("; ".join(r["marks"]) if r["marks"] else "no mark found"))
            return 0 if found == len(args.files) else 1
        if args.command == "accept":
            from .accept import build_accept, check_accept
            block, notes = check_accept(args.accept)
            for w in block:
                print(f"not deliverable: {w}")
            for w in notes:
                print(f"note: {w}")
            out = build_accept(args.accept, args.out, args.lang)
            print(f"Acceptance report: {out}")
            print(f"                   {out.with_suffix('.md')}")
            return 1 if block else 0
        if args.command == "report":
            from .gate import gate_file
            from .report import build_report
            for pid, reasons in gate_file(args.problems, "en"):
                print(f"{pid} shown as a suspicion: " + "; ".join(reasons))
            out = build_report(args.problems, args.out, args.scan, args.lang)
            print(f"Report: {out}")
            print(f"        {out.with_suffix('.md')}")
            return 0
        if args.command == "follow":
            from .follow import follow
            span = tuple(map(int, args.range.split("-"))) if args.range is not None else None
            data = follow(args.input, json.loads(Path(args.plan).read_text(encoding="utf-8")), args.out,
                          only=args.only, span=span, radius=args.radius, scan=args.scan)
            print(f"Inferred {data['filled']} keys. Review paths_*.jpg and motion.json in {args.out}.")
            for r in data["spans"]:
                a, b = r["range"]
                print(f"  #{r['item']} f{a}-{b} {r['method']}: review f{r['review_frame']}")
                decision = r.get("recovery", {})
                if decision.get("flagged"):
                    print(f"    Local recheck: {decision['status']}, {len(decision['flagged'])} flagged "
                          f"transitions, max shift {decision['max_correction_px']:.1f}px. See recovery_*.jpg.")
            print(f"Candidate plan for {data['command']}: {Path(args.out) / 'resolved.json'}")
            return 0
        if args.command in ("patch", "warp"):
            if args.command == "patch":
                from .patch import patch as build
            else:
                from .warp import warp as build
            build(args.input, json.loads(Path(args.plan).read_text(encoding="utf-8")), args.out)
            if (Path(args.out) / "seams.jpg").exists():
                print(f"Inspect adjacent frames in {Path(args.out) / 'seams.jpg'} and review mask_*.jpg.")
            if (Path(args.out) / "donors.json").exists():
                print(f"Review donor locations in {Path(args.out) / 'donors.jpg'} and replay with resolved.json.")
            print(f"Candidate: {Path(args.out) / 'edits.json'}. Review tracking, check, render, verify and blind-test.")
            return 0
        if args.command == "stretch":
            from .stretch import stretch
            a, _, b = args.range.partition("-")
            rep = stretch(args.input, int(a), int(b), args.frames, args.out, args.method, bridge=args.bridge)
            how = f"bridge {a}->{b}" if args.bridge else f"from {a}-{b} (x{rep['factor']})"
            print(f"{rep['output']}: {rep['frames']} frames {how}, {rep['method']}")
            return 0
        if args.command == "mask":
            from .mask import mask
            a, _, b = args.range.partition("-")
            box = [float(v) for v in args.box.split(",")] if args.box else None
            pts = [[float(v) for v in q.split(":")] for q in args.points.split(",")] if args.points else None
            rep = mask(args.input, int(a), int(b), args.out, args.seed, box, pts, args.hand, args.grow,
                       args.feather, args.model, args.device, args.keep_all, backend=args.backend)
            ar = rep["area_pct"]
            print(f"Mask {Path(args.out) / rep['mask']}: frames {a}-{b}, area {ar['min']}-{ar['max']}% of frame, "
                  f"tracker {rep['tracker']['seconds']}s")
            if rep["empty_frames"]:
                print(f"  lost the object on {len(rep['empty_frames'])} frame(s), first {rep['empty_frames'][0]}")
            print(f"Check every tile: {Path(args.out) / rep['sheet']}")
            return 0
        if args.command == "regen":
            from .regen import conform, regen
            if args.import_file:
                rep = conform(args.out, args.import_file)
            else:
                if not args.prompt:
                    raise ValueError("--prompt is required (what to change, and that everything else stays the same)")
                a, _, b = args.range.partition("-")
                opts = dict(o.split("=", 1) for o in args.option)
                rep = regen(args.input, int(a), int(b), args.prompt, args.out, args.image,
                            [float(v) for v in args.crop.split(",")] if args.crop else None, args.resolution,
                            args.max_s, args.min_s, opts, args.adapter, args.yes)
            print(f"Segment {rep['segment'][0]}-{rep['segment'][1]} ({rep['seconds']} s): {Path(args.out) / 'job.json'}")
            if rep.get("quote"):
                q = rep["quote"]
                print(f"Quote from your adapter: {q['quote']}" + (f" ({q['note']})" if q["note"] else ""))
            if rep.get("dry_run"):
                if rep.get("adapter"):
                    print("Dry run: nothing sent or charged. Show the user this quote; rerun with --yes once approved.")
                else:
                    print("No adapter configured: give segment.mp4, the prompt and images in job.json to your own edit "
                          f"tool, then: fixslop regen {args.input} --range {args.range} -o {args.out} --import <result.mp4>")
            else:
                al = rep["alignment"]
                print(f"Result {rep['file']}: motion follows the original with mean difference {al['mean_diff']} "
                      f"(best offset {al['best_offset']} frames). Next: fixslop mask on the region, then an edits.json "
                      f"segment with file + covers {rep['use']['covers']} + mask.")
            return 0
        if args.command == "blind":
            from .blind import blind_sheet, key_path

            def frames_arg(v: str) -> list[int]:
                if "-" in v:
                    span, _, step = v.partition(":")
                    lo, hi = (int(x) for x in span.split("-"))
                    return list(range(lo, hi + 1, int(step or 1)))
                return [int(x) for x in v.split(",")]
            box = [float(v) for v in args.box.split(",")] if args.box else None
            key = blind_sheet(args.original, args.repaired, frames_arg(args.frames), args.out,
                              frames_arg(args.repaired_frames) if args.repaired_frames else None, box, args.width)
            print(f"Sheet: {args.out}. Give only the sheet to a reviewer who did not make the repair; "
                  f"the answer is in {key_path(args.out)}")
            return 0
        if args.command == "check":
            rep = check(args.edits)
            if args.json:
                print(json.dumps(rep, indent=2, ensure_ascii=False))
                return 0
            print(f"Output {rep['output_frames']} frames ({rep['output_s']}s), duration change {rep['duration_change_s']:+.3f}s, "
                  f"audio {rep['audio']} with {rep['audio_joints']} joint(s)")
            for sg in rep["segments"]:
                what = f"src {sg['src'][0]}-{sg['src'][1]}" if "src" in sg else f"file {sg['file']}"
                extra = f" covers {sg['covers'][0]}-{sg['covers'][1]}" if "covers" in sg else ""
                extra += f" protect x{sg['protect']}" if sg["protect"] else ""
                extra += f" inside mask {sg['mask']}" if sg.get("mask") else ""
                print(f"  out {sg['out'][0]:>5}-{sg['out'][1]:<5} {what}{extra}  {sg['note']}")
            for (a, b), (ta, tb) in zip(rep["dropped_source_frames"], rep["dropped_s"]):
                print(f"  dropped source {a}-{b} ({ta:.2f}-{tb:.2f}s)")
            for d in rep["dropped_lines"]:
                print(f"  dropped dialogue: {_dropped_note(d)}")
            print(f"Disk: master about {rep['estimated_master_gb']} GB, peak about {rep['estimated_peak_disk_gb']} GB")
            for w in rep["warnings"]:
                print(f"warning: {w}")
            print("Check: OK (nothing rendered)")
            return 0
        if args.command == "prep":
            from .prep import prep
            roi = [float(v) for v in args.roi.split(",")] if args.roi else None
            rep = prep(args.input, args.out, args.context, roi)
            print(f"{rep['seconds']}s, {rep['shots']} shots; ran {', '.join(rep['ran'])}"
                  + (f"; skipped {', '.join(f'{k} ({v})' for k, v in rep['skipped'].items())}" if rep["skipped"] else ""))
            for k, v in rep["errors"].items():
                print(f"error in {k}: {v}")
            ld = rep["leads"]
            if ld["seams"]:
                print(f"Seams to check across first (possible missed cuts, often joins of generated clips): "
                      f"{', '.join(map(str, ld['seams']))}")
            for k in ("short_shots", "tech", "caption_cut_issues", "interaction_windows", "subtitle_check"):
                if ld[k]:
                    print(f"{k}: {len(ld[k])}")
            speech = rep["speech"] if rep["speech"] is not None else "unchecked"
            print(f"{len(ld['warnings'])} scan warnings; speech: {speech}")
            if rep["variable_frame_rate"]:
                print("Variable frame rate detected. See scan.json for conversion instructions and rescan before editing.")
            if rep["shots_incomplete"]:
                print(f"Check frames manually, visual detection incomplete in: {', '.join(rep['shots_incomplete'])}")
            if rep["shots_without_detected_subjects"]:
                print(f"No hand, face or text detected in: {', '.join(rep['shots_without_detected_subjects'])}")
            print(rep["cost_line"])
            print(f"Prep: {Path(args.out) / 'prep.json'}")
            return 0
        if args.command == "hear":
            from .hear import hear
            a = b = None
            if args.range:
                lo, _, hi = args.range.partition("-")
                a, b = float(lo), float(hi)
            rep = hear(args.input, args.out, args.scan, args.transcript, args.type, args.yes, args.fps, args.detail,
                       args.model, a, b)
            print(f"{rep['range_s'][0]:.1f}-{rep['range_s'][1]:.1f}s at {rep['fps']:g} fps, clip {rep['clip_mb']} MB, "
                  f"about {rep['estimated_input_tokens']:,} input tokens")
            if not rep["backend"]:
                print("No model configured: set GEMINI_API_KEY, or FIXSLOP_AV_BASE_URL + FIXSLOP_AV_API_KEY + "
                      "FIXSLOP_AV_MODEL for an OpenAI-compatible endpoint whose model takes video with sound.")
            elif rep.get("dry_run"):
                print(f"Dry run ({rep['backend']} {rep['model']}): nothing sent. The clip leaves the machine and costs "
                      "tokens; ask the user, then rerun with --yes.")
            else:
                for f in rep["findings"]:
                    print(f"{f.get('check_id', '?')} {f['seconds'][0]:.2f}-{f['seconds'][1]:.2f}s f{f['frames'][0]}-"
                          f"{f['frames'][1]} [{f.get('perceived', '')}, {f.get('confidence', '')}]: {f.get('what', '')}")
                print(f"Speech: {rep['speech']}  music: {rep['music']}  ({len(rep['findings'])} leads; confirm each)")
            print(f"Hear: {Path(args.out) / 'hear.json'}")
            return 0
        if args.command == "look":
            from .look import look
            roi = [float(v) for v in args.roi.split(",")] if args.roi else None
            rep = look(args.input, args.out, args.scan, args.every, args.languages, roi=roi, backend=args.backend)
            print(f"[{rep['backend']}] {rep['frames_examined']} frames examined; {len(rep['text'])} text runs; "
                  f"{rep['counts']['hands']} hands, {rep['counts']['faces']} faces to review"
                  + (f" (roi {rep['roi']})" if rep.get("roi") else ""))
            if rep["shots_incomplete"]:
                print(f"Check frames manually, visual detection incomplete in: {', '.join(rep['shots_incomplete'])}")
            if rep["failed_frames"]:
                first = rep["failed_frames"][0]
                print(f"warning: {len(rep['failed_frames'])} failed frames, first at f{first['frame']} ({first['error']})")
            for i in rep["caption_cut_issues"]:
                print(f"E13 candidate at cut {i['cut']}: {i['what']} ({i['text']!r}, frames {i['frames'][0]}-{i['frames'][1]})")
            for w in rep.get("interaction_windows", []):
                print(f"K1/K3 hand-torso window {w['shot']} f{w['frames'][0]}-{w['frames'][1]} "
                      f"({w['seconds'][0]:.2f}-{w['seconds'][1]:.2f}s): check with frames --step 3")
            for name in rep["face_refs_gallery"] + rep["hands_gallery"] + rep["faces_gallery"]:
                print(f"Gallery: {Path(args.out) / name}")
            if rep["image_cost"]:
                print(cost_line(rep["image_cost"]))
            print(f"Look: {Path(args.out) / 'look.json'}  (candidates only; check each one)")
            return 0
        if args.command == "listen":
            from .listen import listen
            rep = listen(args.input, args.out, args.model, args.language, args.scan, args.engine, args.context, args.look)
            for seg in rep["segments"]:
                tag = f" [{','.join(seg.get('shots', []))}]" if seg.get("shots") else ""
                print(f"{seg['start_s']:7.2f}-{seg['end_s']:6.2f}s  f{seg['start_frame']}-{seg['end_frame']}{tag}  {seg['text']}")
            for c in rep.get("subtitle_check", []):
                d = f" [{', '.join(c['diff'])}]" if c.get("diff") else ""
                print(f"E9 candidate {c['start_s']:.2f}s f{c['start_frame']}-{c['end_frame']}: {c['what']}: "
                      f"said {c['said']!r}, screen {c['on_screen']!r}{d}")
            for key in ("engine_note", "speech"):
                if rep.get(key):
                    print(f"Note: {rep[key]}")
            if rep.get("subtitles"):
                print(f"Subtitles: {rep['subtitles']}")
            print(f"Transcript: {Path(args.out) / 'transcript.json'}  (machine transcript; words can be misheard)")
            return 0
        if args.command == "frames":
            a, _, b = args.range.partition("-")
            box = [float(v) for v in args.box.split(",")] if args.box else None
            print(frames_sheet(args.input, int(a), int(b or a), args.out, args.step, args.width, args.cols, box))
            return 0
        if args.command == "compare":
            print(compare_sheet(args.input, [parse_at(v) for v in args.at], args.out, args.height, args.cols))
            return 0
        if args.command == "match":
            rng = lambda v: tuple(int(x) for x in v.split("-"))  # noqa: E731
            cov, within = rng(args.covers), rng(args.within)
            found = suggest_swaps(args.input, cov, within, [rng(v) for v in args.avoid])
            for r in found:
                print(f"src {r['src'][0]}-{r['src'][1]}  join cost {r['join_cost']}  (before/after {r['joins']})")
            if not found:
                need = cov[1] - cov[0] + 1
                spare = (within[1] - within[0] + 1) - need
                print(f"No candidate: {args.within} has {max(0, spare)} frames outside {args.covers}, and a swap needs "
                      f"{need} clean frames in a row that do not overlap it or --avoid. Widen --within, swap a shorter "
                      "range, or use stretch --bridge / CUT instead.")
            return 0
        if args.command == "render":
            rec = render(args.edits, args.keep_work)
            print(f"Master: {rec['master']['path']} ({rec['master']['frames']} frames, "
                  f"duration change {rec['duration_change_s']:+.3f}s)")
            if rec["audio_joints_s"]:
                print(f"Audio joints at: {', '.join(f'{t:.2f}s' for t in rec['audio_joints_s'])}")
            if rec["delivery"]:
                print(f"Delivery: {rec['delivery']}")
            for d in rec.get("dropped_lines", []):
                if not d.get("silent"):
                    print(f"warning: cutting {d['dropped'][0]}-{d['dropped'][1]}: {_dropped_note(d)}")
            return 0
        if args.command == "verify":
            res = verify(args.edits)
            for c in res["checks"]:
                if not c["passed"]:
                    print(f"FAILED {c['check']}: {json.dumps(c, ensure_ascii=False)}")
            print(f"Copied frames identical: {res['kept_frames_identical']} (of which moved from elsewhere: "
                  f"{res['moved_frames']}); changed frames: {res['changed_frames']}; "
                  f"duration change {res['duration_change_s']:+.3f}s")
            for c in res["checks"]:
                if c["check"] in ("master_timing", "delivery_timing") and c["passed"]:
                    print(f"Timing ({c['check']}): {c['observed']}/{c['frames']} frames at {c['fps']} fps")
                elif c["check"] == "outside_mask_unchanged":
                    print(f"Outside the mask, segment {c['segment']}: {c['identical']}/{c['frames']} frames identical")
                elif c["check"] == "protected_region":
                    print(f"Protected region {c['box']} ({c['mode']}), segment {c['segment']}: "
                          f"{c['identical']}/{c['frames']} frames identical")
                elif c["check"].startswith("audio"):
                    print(f"Audio ({c['check']}): {'identical as planned' if c['passed'] else 'DIFFERENT'}")
            print(f"Verify: {'PASSED' if res['passed'] else 'FAILED'}")
            return 0 if res["passed"] else 2
        if args.command == "fix":
            report = json.loads(Path(args.report).read_text(encoding="utf-8"))
            approve = [x.strip() for x in args.approve.split(",") if x.strip()]
            audit = fix(args.input, report, args.out, approve, args.approve_safe, _parse_methods(args.method))
            for record in audit["repairs"]:
                print(f"{record['id']} {record['defect']} {record['method']}: {record['outcome']}")
            p = audit["preservation"]
            print(f"Untouched frames identical: {p['untouched_frames_identical']}/{p['untouched_frames_compared']}")
            print(f"Verdict: {audit['verdict']}. Credits spent: 0. Audit: {Path(args.out) / 'audit.json'}")
            return 0 if audit["verdict"] in ("repaired", "partially_repaired") else 2
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
        item = next((f for f in report["findings"] if f["id"] == args.id), None)
        if item is None:
            raise ValueError(f"unknown finding id: {args.id}")
        info = report["input"]
        request = EditRequest(item["id"], item["defect"], item["start_frame"], item["end_frame"], info["fps"],
                              info["width"], info["height"])
        print(json.dumps(DryRunProvider().preview(request).to_dict(), indent=2))
        return 0
    except (MediaError, ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
