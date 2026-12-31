"""Local HTML report from problems.json: verdict, a timeline of where each problem sits, the problem
classes (K1-K9), one card per problem with evidence and its repair menu, the plan and what was not
checked. Static files only (report.html, report.md + report_files/), so it opens from disk and can be zipped.
The Markdown copy has the same content without the clickable timeline, for chat, GitHub and notes apps.

The words in problems.json are already in the user's language; `lang` only switches the page's own
labels (zh or en)."""

from __future__ import annotations

import html
import json
import shutil
from pathlib import Path

from PIL import Image, ImageDraw

from . import gate
from . import watermark as wm
from .timeline import extract_frames

SEVERITIES = ["blocker", "major", "minor", "trivial"]
CLASSES = ["K1", "K2", "K3", "K4", "K5", "K6", "K7", "K8", "K9"]
FRONT = {"K1", "K2", "K3", "K4"}

CLASS_NAMES = {
    "zh": {"K1": "肢体与身体结构", "K2": "商品展示", "K3": "物理与常识", "K4": "声音与口型", "K5": "脸与身份",
           "K6": "连续性", "K7": "文字与字幕", "K8": "画质与技术", "K9": "剪辑、节奏与内容", "K10": "发布风险"},
    "en": {"K1": "Limbs and body", "K2": "Product display", "K3": "Physics and common sense",
           "K4": "Sound and lip sync", "K5": "Face and identity", "K6": "Continuity", "K7": "Text and captions",
           "K8": "Image quality", "K9": "Editing, pacing, content", "K10": "Publishing risk"},
}

# references/video-types.md: per video type, the classes that start at blocker / major, in priority order.
# Front classes not listed start at major; the rest at minor.
TYPES = {
    "ecommerce": (["K2", "K1"], ["K3", "K4", "K5", "K6", "K7"]),
    "drama": (["K1", "K4", "K5"], ["K3", "K6", "K7"]),
    "talking": (["K4", "K1", "K5"], ["K7"]),
    "animal": (["K1"], ["K3", "K4", "K5", "K6"]),
    "ambient": (["K3", "K1"], ["K4", "K7"]),
    "dance": (["K1"], ["K3", "K5", "K6"]),
    "mv": (["K4", "K1"], ["K5", "K6", "K7"]),
    "explainer": (["K7"], ["K1", "K3"]),
    "unknown": (["K1", "K2", "K3"], ["K4", "K5", "K6"]),
}

L = {
    "zh": {
        "title": "瑕疵报告", "eyebrow": "FixSlop 检查报告", "kind": "检查报告", "verdict": "结论", "core": "核心关注",
        "type_hint": "类型判断不对请告诉我，排序会跟着变。",
        "blocker": "致命", "major": "严重", "minor": "一般", "trivial": "轻微",
        "blocker_d": "不修不能发", "major_d": "一眼可见", "rest_d": "一般 / 轻微", "money_d": "推荐方案合计，占整条重抽",
        "free": "免费", "frames": "帧", "shots": "个镜头", "cut": "切镜", "whole": "全片",
        "s_tl": "问题在时间线上的位置", "s_tl_d": "每行一个问题，颜色是严重程度；点色条跳到对应问题。",
        "s_cls": "按问题大类看", "s_cls_d": "K1–K4 是前置大类，所有视频都先查。",
        "th_class": "大类", "th_attr": "属性", "th_level": "起算级别", "th_found": "发现的问题", "th_state": "检查状态",
        "front": "前置", "core_tag": "核心", "none": "没有发现", "sus": "条怀疑",
        "checked": "已查", "partly": "部分查", "not_checked": "没查",
        "s_prob": "问题和修复方案", "s_prob_d": "按严重程度排序；绿色行是推荐方案。",
        "th_opt": "方案", "th_plan": "做法", "th_effect": "效果", "th_cost": "花费", "th_dur": "时长", "th_side": "副作用",
        "rec": "推荐", "ask": "你来定", "maybe": "可能是故意的", "why": "定级",
        "s_plan": "建议怎么做", "s_plan_d": "先做会影响其他问题的决定，再一次性修复。", "order": "顺序",
        "bundle": "推荐方案合计", "total": "合计", "needs": "开始前需要",
        "s_scope": "检查范围", "s_scope_d": "干净的报告不等于干净的视频。下面是查了什么、没查什么。",
        "blind": "已知盲区", "notes": "提示（不算问题）", "suspicions": "没能确认的怀疑", "if_confirmed": "若确认：", "why_not": "没算作问题的原因：", "dismissed": "排除的工具报告",
        "reply": "选择方案时回复，例如",
        "footer": "由 JuneYaooo/fixslop 生成。帧号从 0 开始，区间包含首尾两帧。问题编号按严重程度排序。视觉判断是第一轮检查，重要的问题请自己再看一眼。",
        "full": "全图", "zoom": "放大",
        "s_list": "问题一览", "th_id": "编号", "th_sev": "严重程度", "th_when": "时间", "th_prob": "问题", "th_rec": "推荐方案",
        "count": "数量", "html": "网页版（带可点击的时间线）：", "timeline_img": "全片缩略图，从左到右",
    },
    "en": {
        "title": "defect report", "eyebrow": "FixSlop check report", "kind": "Check report", "verdict": "Verdict", "core": "Focus",
        "type_hint": "If the video type is wrong, say so and the ranking changes with it.",
        "blocker": "Blocker", "major": "Major", "minor": "Minor", "trivial": "Trivial",
        "blocker_d": "must fix before publishing", "major_d": "visible at a glance", "rest_d": "minor / trivial",
        "money_d": "recommended fixes, share of a full re-roll",
        "free": "free", "frames": "frames", "shots": "shots", "cut": "cut", "whole": "whole video",
        "s_tl": "Where the problems are", "s_tl_d": "One row per problem, coloured by severity; click a bar to jump to it.",
        "s_cls": "By problem class", "s_cls_d": "K1–K4 come first and are checked on every video.",
        "th_class": "Class", "th_attr": "Role", "th_level": "Starts at", "th_found": "Found", "th_state": "Checked",
        "front": "first", "core_tag": "core", "none": "nothing found", "sus": "suspicion(s)",
        "checked": "checked", "partly": "partly checked", "not_checked": "not checked",
        "s_prob": "Problems and repairs", "s_prob_d": "Sorted by severity; the green row is the recommended option.",
        "th_opt": "Option", "th_plan": "What", "th_effect": "Result", "th_cost": "Cost", "th_dur": "Length",
        "th_side": "Side effects", "rec": "recommended", "ask": "your call", "maybe": "may be intentional",
        "why": "Severity", "s_plan": "What to do", "s_plan_d": "Make the decisions that affect other problems first, then repair in one pass.",
        "order": "Order", "bundle": "Recommended fixes", "total": "Total", "needs": "Needed before starting",
        "s_scope": "What was checked", "s_scope_d": "A clean report is not a clean video. This is what was and was not checked.",
        "blind": "Known blind spots", "notes": "Notes (not problems)", "suspicions": "Suspicions not confirmed", "if_confirmed": "if confirmed: ", "why_not": "Not counted as a problem because:", "dismissed": "Tool reports dismissed",
        "reply": "Reply with your choices, e.g.",
        "footer": "Made by JuneYaooo/fixslop. Frame numbers start at 0 and ranges include both ends. Problems are numbered by severity. Visual judgements are a first pass; look again at anything important.",
        "full": "full frame", "zoom": "zoomed",
        "s_list": "Problems at a glance", "th_id": "ID", "th_sev": "Severity", "th_when": "When", "th_prob": "Problem",
        "th_rec": "Recommended", "count": "Count", "html": "Web version (clickable timeline): ",
        "timeline_img": "thumbnails across the whole video, left to right",
    },
}


def _e(x) -> str:
    return html.escape("" if x is None else str(x))


def _spans(p: dict, fps: float) -> list[tuple[float, float]]:
    """Problem time ranges in seconds; [] means the whole video."""
    sec = p.get("seconds")
    if sec:
        pairs = sec if isinstance(sec[0], list) else [sec]
        return [(float(a), float(b)) for a, b in pairs]
    fr = p.get("frames")
    if fr:
        pairs = fr if isinstance(fr[0], list) else [fr]
        return [(a / fps, (b + 1) / fps) for a, b in pairs]
    return []


def _first_frames(p: dict) -> list[int] | None:
    fr = p.get("frames")
    if not fr:
        return None
    return fr[0] if isinstance(fr[0], list) else fr


def _when(p: dict, fps: float, t: dict) -> str:
    spans = _spans(p, fps)
    when = "、".join(f"{a:.2f}–{b:.2f} s" for a, b in spans) if spans else t["whole"]
    fr = p.get("frames")
    if fr:
        pairs = fr if isinstance(fr[0], list) else [fr]
        when += " · " + ", ".join(f"f{a}–{b}" for a, b in pairs)
    return when


def _sorted_suspicions(data: dict) -> list[dict]:
    """Suspicions that would be the most severe if confirmed come first (a blocker held back for want of review
    must not sink below trivia)."""
    rank = lambda x: SEVERITIES.index(x["planned_severity"]) if x.get("planned_severity") in SEVERITIES else len(SEVERITIES)
    return sorted(data.get("suspicions", []), key=rank)


def _classes(p: dict) -> list[str]:
    c = p.get("class") or []
    return [c] if isinstance(c, str) else list(c)


def _levels(type_id) -> tuple[list[str], list[str]]:
    """Classes starting at blocker / major. A mixed video lists several types (main one first): each class takes
    the higher start of any of them, so nothing either type cares about is checked less."""
    ids = [type_id] if isinstance(type_id, str) or not type_id else list(type_id)
    blk, maj = [], []
    for i in ids:
        b, m = TYPES.get(i, TYPES["unknown"])
        blk += [k for k in b if k not in blk]
        maj += [k for k in m if k not in maj]
    return blk, [k for k in maj if k not in blk]


def _order(type_id) -> list[str]:
    blk, maj = _levels(type_id)
    seen = []
    for k in blk + maj + CLASSES:
        if k not in seen:
            seen.append(k)
    return seen


def start_level(type_id, k: str) -> str:
    blk, maj = _levels(type_id)
    if k in blk:
        return "blocker"
    if k in maj or k in FRONT:
        return "major"
    return "minor"


def sort_problems(problems: list[dict], type_id) -> list[dict]:
    order = _order(type_id)
    vis = {"obvious": 0, "paused": 1, "zoomed": 2}

    def key(p):
        ks = _classes(p) or ["K9"]
        return (SEVERITIES.index(p.get("severity", "minor")) if p.get("severity") in SEVERITIES else 9,
                min(order.index(k) if k in order else 99 for k in ks),
                vis.get(p.get("visibility"), 3))
    return sorted(problems, key=key)


def _draw_box(img: Image.Image, box, width: int) -> None:
    d = ImageDraw.Draw(img)
    boxes = box if box and isinstance(box[0], list) else [box]
    for b in boxes:
        x, y, w, h = b
        W, H = img.size
        d.rectangle([x * W, y * H, (x + w) * W, (y + h) * H], outline=(229, 72, 77), width=width)


def _zoom_box(box: list[float]) -> list[float]:
    """Grow a problem box so the zoom shows some surroundings."""
    x, y, w, h = box
    side = max(w, h) * 1.6
    cx, cy = x + w / 2, y + h / 2
    zw, zh = min(1.0, max(side, w * 1.3)), min(1.0, max(side * 0.75, h * 1.3))
    zx = min(max(0.0, cx - zw / 2), 1 - zw)
    zy = min(max(0.0, cy - zh / 2), 1 - zh)
    return [round(zx, 4), round(zy, 4), round(zw - 1e-4, 4), round(zh - 1e-4, 4)]


def _evidence(p: dict, video: Path, base: Path, assets: Path) -> list[tuple[str, str]]:
    """(relative path, caption) pairs: an auto full frame with the box drawn and a zoom, then any
    evidence images listed in problems.json (copied next to the report)."""
    out = []
    fr = _first_frames(p)
    box = p.get("box")
    if fr and video.exists():
        n = int(p["evidence_frame"] if p.get("evidence_frame") is not None else (fr[0] + fr[1]) // 2)
        tmp = assets / "_tmp"
        full = extract_frames(video, [n], 420, tmp)[n]
        img = Image.open(full).convert("RGB")
        if box:
            _draw_box(img, box, 3)
        name = f"{p['id']}_f{n}.jpg"
        wm.save(img, assets / name, 88)
        out.append((f"{assets.name}/{name}", f"f{n}"))
        if box and not isinstance(box[0], list) and box[2] * box[3] < 0.5:
            z = extract_frames(video, [n], 640, tmp / "z", _zoom_box(box))[n]
            zname = f"{p['id']}_f{n}_zoom.jpg"
            wm.mark_file(z, assets / zname, 90)
            out.append((f"{assets.name}/{zname}", f"f{n} zoom"))
        shutil.rmtree(tmp, ignore_errors=True)
    for k, ev in enumerate(p.get("evidence") or []):
        path, cap = (ev, "") if isinstance(ev, str) else (ev.get("path"), ev.get("caption", ""))
        src = Path(path) if Path(path).is_absolute() else base / path
        if src.exists():  # the index keeps same-named images from different folders apart
            dst = wm.mark_file(src, assets / f"{p['id']}_e{k}_{src.stem}.jpg")
            out.append((f"{assets.name}/{dst.name}", cap))
    return out


def _strip(video: Path, frames: int, assets: Path, n: int = 12) -> str | None:
    if not video.exists():
        return None
    picks = [round(i * (frames - 1) / (n - 1)) for i in range(n)]
    got = extract_frames(video, picks, 160, assets / "_strip")
    ims = [Image.open(got[f]).convert("RGB") for f in picks]
    w, h = ims[0].size
    sheet = Image.new("RGB", (w * n, h), "black")
    for i, im in enumerate(ims):
        sheet.paste(im, (i * w, 0))
    wm.save(sheet, assets / "strip.jpg", 85)
    shutil.rmtree(assets / "_strip", ignore_errors=True)
    return f"{assets.name}/strip.jpg"


def share(seconds: float, clip_s: float | None) -> str:
    """Paid repaint as a share of regenerating the whole clip once (paid video models bill by the second)."""
    if not clip_s or clip_s <= 0:
        return ""
    pct = 100 * seconds / clip_s
    return "<1%" if pct < 1 else f"{min(100, round(pct))}%"


def regen_text(seconds: float, clip_s: float | None, lang: str) -> str:
    s = share(seconds, clip_s)
    if lang == "zh":
        return f"重画 {seconds:g} 秒" + (f" · 约整条重抽的 {s}" if s else "")
    return f"repaints {seconds:g} s" + (f" · ~{s} of a full re-roll" if s else "")


def _paid(opt: dict) -> bool:
    return bool(opt.get("regen_s"))


def _cost(opt: dict, t: dict) -> str:
    if opt.get("cost") is not None:
        return str(opt["cost"])
    if opt.get("_cost_text"):
        return opt["_cost_text"]
    return t["free"] if not _paid(opt) else regen_text(float(opt["regen_s"]), None, t.get("_lang", "en"))


def _dur(opt: dict) -> str:
    d = opt.get("duration_change_s")
    if d is None or d == 0:
        return "0"
    return f"{d:+.1f} s"


def build_report(problems_json: str | Path, out: str | Path | None = None, scan_json: str | Path | None = None,
                 lang: str | None = None) -> Path:
    pj = Path(problems_json)
    base = pj.parent
    data = json.loads(pj.read_text(encoding="utf-8"))
    lang = (lang or data.get("lang") or "zh").lower()
    if lang not in L:
        lang = "en"
    data, _ = gate.apply(data, lang)  # a finding that fails the gate is shown as a suspicion, never a problem
    t = L[lang]
    names = CLASS_NAMES[lang]
    scan_path = Path(scan_json) if scan_json else base / "scan.json"
    scan = json.loads(scan_path.read_text(encoding="utf-8")) if scan_path.exists() else {}
    inp = scan.get("input", {})
    vid = data.get("video") or inp.get("path") or ""
    video = Path(vid) if Path(vid).is_absolute() else base / vid
    if not video.exists() and inp.get("path"):
        video = Path(inp["path"])
    fps_s = str(inp.get("fps", "30"))
    num, _, den = fps_s.partition("/")
    fps = float(num) / float(den or 1)
    seconds = float(inp.get("seconds") or 0) or 1.0
    nframes = int(inp.get("frames") or round(seconds * fps))
    # Frame-only annotations on a variable-rate original need the actual presentation clock.
    times = scan.get("frame_times")
    if times:
        if len(times) != nframes + 1:
            raise ValueError("scan frame times and frame count disagree, rescan the video")
        for item in data.get("problems", []):
            fr = item.get("frames")
            if fr and not item.get("seconds"):
                pairs = fr if isinstance(fr[0], list) else [fr]
                if any(not 0 <= a <= b < nframes for a, b in pairs):
                    raise ValueError("problem frames outside the scanned timeline")
                item["seconds"] = [[times[a], times[b + 1]] for a, b in pairs]
    out = Path(out) if out else base / "report.html"
    assets = out.parent / (out.stem + "_files")
    # ignore_errors: on exFAT drives macOS keeps ._ sidecar files that vanish with their main file mid-delete
    shutil.rmtree(assets, ignore_errors=True)
    assets.mkdir(parents=True, exist_ok=True)

    type_id = data.get("video_type_id") or "unknown"
    probs = sort_problems(data.get("problems", []), type_id)
    counts = {s: sum(1 for p in probs if p.get("severity") == s) for s in SEVERITIES}
    clip_s = float(inp.get("seconds") or 0) or None
    for p in probs:
        for o in p.get("options", []):
            if _paid(o):
                o["_cost_text"] = regen_text(float(o["regen_s"]), clip_s, lang)
    rec_s = sum(float(o.get("regen_s") or 0) for p in probs for o in p.get("options", []) if o.get("recommended"))
    rec_total = (share(rec_s, clip_s) or regen_text(rec_s, None, lang)) if rec_s else t["free"]
    strip = _strip(video, nframes, assets)
    cuts = [s["start_s"] for s in scan.get("shots", [])[1:]]
    marks = [{"s": c, "label": f"{c:.2f} s {t['cut']}"} for c in cuts] + list(data.get("marks", []))

    def pct(s):
        return max(0.0, min(100.0, 100 * s / seconds))

    h = []
    name = Path(vid).name or pj.stem
    h.append(f"<!doctype html><html lang=\"{lang}\"><head><meta charset=\"utf-8\">{wm.html_head()}"
             f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
             f"<title>{_e(Path(name).stem)} {t['title']}</title>{FONTS}<style>{CSS}</style></head><body>{WATERMARK}<div class=\"wrap\">"
             f"{brand_bar(t['kind'])}")
    # hero
    specs = [f"{seconds:.2f} s", f"{inp.get('width', '?')}×{inp.get('height', '?')}", f"{fps:g} fps",
             f"{nframes} {t['frames']}", f"{len(scan.get('shots', []))} {t['shots']}"]
    if inp.get("variable_frame_rate"):
        specs[2] = f"VFR · ≈{fps:g} fps"
    h.append(f"<header class=\"hero\"><div>"
             f"<h1>{_e(name)}</h1><div class=\"specs mono\">{''.join(f'<span>{_e(s)}</span>' for s in specs)}</div></div>"
             f"<div class=\"verdict\"><span class=\"typechip\">{_e(data.get('video_type', ''))}</span>"
             f"<div class=\"label\">{t['verdict']}</div><div class=\"big\">{_e(data.get('verdict', ''))}</div>"
             f"<div class=\"sub\">{t['core']}：{_e(data.get('core', ''))}。{t['type_hint']}</div></div></header>")
    h.append("<div class=\"stats\">"
             f"<div class=\"stat blocker\"><b>{counts['blocker']}</b><small>{t['blocker']} · {t['blocker_d']}</small></div>"
             f"<div class=\"stat major\"><b>{counts['major']}</b><small>{t['major']} · {t['major_d']}</small></div>"
             f"<div class=\"stat\"><b>{counts['minor'] + counts['trivial']}</b><small>{t['rest_d']}</small></div>"
             f"<div class=\"stat money\"><b class=\"mono\">{rec_total}</b><small>{t['money_d']}</small></div></div>")
    # timeline
    h.append(f"<section><div><h2><span class=\"n\">01</span>{t['s_tl']}</h2><p class=\"sub\">{t['s_tl_d']}</p></div>"
             "<div class=\"tl\"><div class=\"tl-scroll\"><div class=\"tl-inner\"><div class=\"track\">")
    if strip:
        h.append(f"<img class=\"strip\" src=\"{strip}\" alt=\"\">")
    h.append("<div class=\"marks\">" + "".join(
        f"<div class=\"mark\" style=\"left:{pct(m['s']):.2f}%\"><span>{_e(m['label'])}</span></div>" for m in marks)
        + "</div></div><div class=\"ruler\">")
    step = 2 if seconds <= 30 else 5 if seconds <= 90 else 15
    tk = 0
    while tk <= seconds:
        h.append(f"<i style=\"left:{pct(tk):.2f}%{';transform:none' if tk == 0 else ''}\">{tk}s</i>")
        tk += step
    h.append("</div>")
    for p in probs:
        sev = p.get("severity", "minor")
        bars = "".join(f"<a class=\"bar {sev}\" href=\"#{_e(p['id'])}\" style=\"left:{pct(a):.2f}%;width:{max(pct(b) - pct(a), 0.4):.2f}%\"></a>"
                       for a, b in (_spans(p, fps) or [(0, seconds)]))
        h.append(f"<div class=\"lane\"><div class=\"name\"><span class=\"dot {sev}\"></span><b class=\"mono\">{_e(p['id'])}</b> "
                 f"{_e(p.get('short') or p.get('label', ''))}</div><div class=\"bar-area\">{bars}</div></div>")
    h.append("</div></div><div class=\"legend\">" + "".join(
        f"<span><span class=\"dot {s}\"></span>{t[s]}</span>" for s in SEVERITIES if counts[s]) + "</div></div></section>")
    # class matrix
    status = data.get("class_status", {})
    h.append(f"<section><div><h2><span class=\"n\">02</span>{t['s_cls']}</h2><p class=\"sub\">{t['s_cls_d']}</p></div>"
             f"<div class=\"matrix-wrap\"><table class=\"matrix\"><thead><tr><th>{t['th_class']}</th><th>{t['th_attr']}</th>"
             f"<th>{t['th_level']}</th><th>{t['th_found']}</th><th>{t['th_state']}</th></tr></thead><tbody>")
    blk, maj = _levels(type_id)
    for k in CLASSES:
        tags = (f"<span class=\"tag front\">{t['front']}</span>" if k in FRONT else "") + \
               (f"<span class=\"tag core\">{t['core_tag']}</span>" if k in blk else "")
        lvl = start_level(type_id, k)
        found = "".join(f"<a class=\"find {p.get('severity')}\" href=\"#{_e(p['id'])}\">{_e(p['id'])}</a>"
                        for p in probs if k in _classes(p))
        nsus = sum(1 for s in data.get("suspicions", []) if k in _classes(s))
        if nsus:
            found += f"<a class=\"find\" href=\"#scope\">{nsus} {t['sus']}</a>"
        none_html = '<span class="none">' + t['none'] + '</span>'
        st = status.get(k, {})
        state = st.get("state", "checked")
        h.append(f"<tr class=\"{'front' if k in FRONT else ''}\"><td><span class=\"kcode\">{k}</span> {names[k]}</td><td>{tags}</td>"
                 f"<td><span class=\"sev\"><span class=\"dot {lvl}\"></span>{t[lvl]}</span></td>"
                 f"<td>{found or none_html}</td>"
                 f"<td class=\"state {state}\">{t.get(state, state)}{('：' if lang == 'zh' else ': ') + _e(st['note']) if st.get('note') else ''}</td></tr>")
    h.append("</tbody></table></div></section>")
    # cards
    figs_by: dict[str, list[tuple[str, str]]] = {}
    h.append(f"<section><div><h2><span class=\"n\">03</span>{t['s_prob']}</h2><p class=\"sub\">{t['s_prob_d']}</p></div><div class=\"cards\">")
    for p in probs:
        sev = p.get("severity", "minor")
        when = _when(p, fps, t)
        chips = [f"<span class=\"pid\">{_e(p['id'])}</span>", f"<span class=\"chip sev-{sev}\">{t[sev]}</span>"]
        chips += [f"<span class=\"chip k\">{k} {names.get(k, '')}</span>" for k in _classes(p)]
        if p.get("type"):
            chips.append(f"<span class=\"chip mono\">{_e(p['type'])}</span>")
        chips.append(f"<span class=\"chip mono\">{_e(when)}</span>")
        if p.get("location"):
            chips.append(f"<span class=\"chip\">{_e(p['location'])}</span>")
        if p.get("may_be_intentional"):
            chips.append(f"<span class=\"chip\">{t['maybe']}</span>")
        figs = figs_by[p["id"]] = _evidence(p, video, base, assets)
        fig_html = "".join(f"<figure><img src=\"{_e(src)}\" alt=\"{_e(cap)}\" loading=\"lazy\"><figcaption>{_e(cap)}</figcaption></figure>"
                           for src, cap in figs)
        rows = []
        for o in p.get("options", []):
            badge = f"<span class=\"rec-badge\">{t['rec']}</span>" if o.get("recommended") else \
                    (f"<span class=\"ask-badge\">{t['ask']}</span>" if o.get("ask") else "")
            cost = _cost(o, t)
            rows.append(f"<tr class=\"{'rec' if o.get('recommended') else ''}\"><td class=\"code\">{_e(o.get('label') or o.get('code'))}{badge}</td>"
                        f"<td>{_e(o.get('plan'))}</td><td>{_e(o.get('effect'))}</td>"
                        f"<td class=\"price {'paid' if _paid(o) else ''}\">{_e(cost)}</td>"
                        f"<td class=\"mono\">{_dur(o)}</td><td>{_e(o.get('side_effects'))}</td></tr>")
        opts = (f"<div class=\"opts-wrap\"><table class=\"opts\"><thead><tr><th>{t['th_opt']}</th><th>{t['th_plan']}</th>"
                f"<th>{t['th_effect']}</th><th>{t['th_cost']}</th><th>{t['th_dur']}</th><th>{t['th_side']}</th></tr></thead>"
                f"<tbody>{''.join(rows)}</tbody></table></div>") if rows else ""
        why = f"<p class=\"why\">{t['why']}：{_e(p['why'])}</p>" if p.get("why") else ""
        h.append(f"<article class=\"card {sev}\" id=\"{_e(p['id'])}\"><div class=\"card-head\"><div class=\"chips\">{''.join(chips)}</div>"
                 f"<h3>{_e(p.get('label', ''))}</h3></div><div class=\"card-body\"><div class=\"figs\">{fig_html}</div>"
                 f"<div class=\"facts\"><p>{_e(p.get('note', ''))}</p>{why}{opts}</div></div></article>")
    h.append("</div></section>")
    # plan
    plan, needs = data.get("plan", []), data.get("needs", [])
    recs = [(p, o) for p in probs for o in p.get("options", []) if o.get("recommended")]
    h.append(f"<section><div><h2><span class=\"n\">04</span>{t['s_plan']}</h2><p class=\"sub\">{t['s_plan_d']}</p></div><div class=\"plan\">")
    if plan:
        h.append(f"<div class=\"panel\"><h3>{t['order']}</h3><ol class=\"steps\">" + "".join(
            f"<li><div><b>{_e(s.get('title') if isinstance(s, dict) else s)}</b><span>{_e(s.get('detail', '') if isinstance(s, dict) else '')}</span></div></li>"
            for s in plan) + "</ol></div>")
    h.append(f"<div class=\"panel\"><h3>{t['bundle']}</h3><table class=\"bundle\">" + "".join(
        f"<tr><td><b class=\"mono\">{_e(p['id'])}</b> {_e(p.get('short') or p.get('label'))} · {_e(o.get('plan'))}</td>"
        f"<td class=\"price {'paid' if _paid(o) else ''}\">{_e(_cost(o, t))}</td></tr>" for p, o in recs)
        + f"<tr class=\"total\"><td>{t['total']}</td><td class=\"price paid\">{rec_total}</td></tr></table>")
    reply = ", ".join(f"{p['id']}-{o.get('code')}" for p, o in recs)
    h.append(f"<div class=\"need\"><b>{t['needs']}</b>" + "".join(f"<span>{_e(n)}</span>" for n in needs)
             + (f"<span>{t['reply']} <code>{_e(reply)}</code></span>" if reply else "") + "</div></div></div></section>")
    # scope
    groups = [(t["checked"], data.get("checked_notes") or data.get("checked", [])),
              (t["partly"], [f"{k}: {v}" for k, v in data.get("partly_checked", {}).items()]),
              (t["not_checked"], [f"{k}: {v}" for k, v in data.get("not_checked", {}).items()]),
              (t["blind"], data.get("blind_spots", [])),
              (t["notes"], data.get("notes", []))]
    h.append(f"<section id=\"scope\"><div><h2><span class=\"n\">05</span>{t['s_scope']}</h2><p class=\"sub\">{t['s_scope_d']}</p></div><div class=\"scope\">")
    for title, items in groups:
        if items:
            h.append(f"<div class=\"panel\"><h3>{title}</h3><ul>" + "".join(f"<li>{_e(i)}</li>" for i in items) + "</ul></div>")
    h.append("</div>")
    sus = _sorted_suspicions(data)
    sus_figs: list[list[tuple[str, str]]] = []
    if sus:
        h.append(f"<div class=\"panel\"><h3>{t['suspicions']}</h3>")
        for i, s in enumerate(sus):
            s = dict(s, id=s.get("id") or f"S{i + 1:03d}")
            figs = _evidence(s, video, base, assets)
            pick = figs[-1:] if s.get("evidence") else figs[:1]
            sus_figs.append(pick)
            img = "".join(f"<img src=\"{_e(src)}\" alt=\"{_e(cap)}\" loading=\"lazy\">" for src, cap in pick)
            fr = s.get("frames")
            ps = s.get("planned_severity")
            head = " · ".join(x for x in [" ".join(_classes(s)), f"f{fr[0]}–{fr[1]}" if fr and not isinstance(fr[0], list) else "",
                                          f"{t['if_confirmed']}{t[ps]}" if ps in SEVERITIES else ""] if x)
            why = "".join(f"<li>{_e(r)}</li>" for r in s.get("why_not", []))
            why = f"<p class=\"muted\">{t['why_not']}</p><ul>{why}</ul>" if why else ""
            h.append(f"<div class=\"sus\">{img}<div class=\"facts\"><p><b class=\"mono\">{_e(head)}</b> {_e(s.get('what'))}</p>{why}</div></div>")
        h.append("</div>")
    dis = data.get("dismissed", [])
    if dis:
        h.append(f"<div class=\"panel\"><h3>{t['dismissed']}</h3><ul>" + "".join(
            f"<li>{_e(d.get('source'))}: {_e(d.get('reason'))}</li>" for d in dis) + "</ul></div>")
    h.append(f"</section><footer>{BRAND_MARK}<span>{t['footer']}{wm.zw_encode()}</span></footer></div></body></html>")
    out.write_text("".join(h), encoding="utf-8")
    out.with_suffix(".md").write_text(
        _report_md(data, lang, name, specs, probs, counts, rec_total, strip, fps, figs_by, sus_figs, out.name),
        encoding="utf-8")
    shutil.rmtree(assets / "_tmp", ignore_errors=True)
    return out


def md_cell(x) -> str:
    """Text that is safe inside a Markdown table cell."""
    return ("" if x is None else str(x)).replace("|", "\\|").replace("\n", " ")


def md_img(src: str, cap: str = "") -> str:
    return f"![{md_cell(cap)}](<{src}>)"


def md_figs(figs: list[tuple[str, str]]) -> str:
    """Images side by side, caption underneath: a one-row table renders that way on GitHub and most viewers."""
    if not figs:
        return ""
    return ("| " + " | ".join(md_cell(c) or " " for _, c in figs) + " |\n|" + "---|" * len(figs) + "\n| "
            + " | ".join(md_img(s, c) for s, c in figs) + " |\n")


def _report_md(data, lang, name, specs, probs, counts, rec_total, strip, fps, figs_by, sus_figs, html_name) -> str:
    t, names = L[lang], CLASS_NAMES[lang]
    colon = "：" if lang == "zh" else ": "
    type_id = data.get("video_type_id") or "unknown"
    m = [wm.md_head(), "", f"# {name} · {t['kind']}", "", "`" + " · ".join(specs) + "`", ""]
    if data.get("video_type"):
        m.append(f"**{data['video_type']}**" + (f" — {t['core']}{colon}{data['core']}" if data.get("core") else ""))
        m.append("")
    m += [f"> **{t['verdict']}{colon}{data.get('verdict', '')}**", "", f"<sub>{t['type_hint']}</sub>", "",
          f"| {t['blocker']} | {t['major']} | {t['rest_d']} | {t['money_d']} |", "|---|---|---|---|",
          f"| {counts['blocker']} | {counts['major']} | {counts['minor'] + counts['trivial']} | {rec_total} |", ""]
    # 1. at a glance (stands in for the clickable timeline)
    m += [f"## 1. {t['s_list']}", ""]
    if strip:
        m += [md_img(strip, t["timeline_img"]), ""]
    if probs:
        m += [f"| {t['th_id']} | {t['th_sev']} | {t['th_when']} | {t['th_prob']} | {t['th_rec']} |", "|---|---|---|---|---|"]
        for p in probs:
            rec = next((o for o in p.get("options", []) if o.get("recommended")), None)
            rec_s = f"{rec.get('label') or rec.get('code')} · {rec.get('plan', '')} · {_cost(rec, t)}" if rec else ""
            m.append(f"| [{p['id']}](#{p['id'].lower()}) | {t.get(p.get('severity'), p.get('severity'))} | {md_cell(_when(p, fps, t))} "
                     f"| {md_cell(p.get('label'))} | {md_cell(rec_s)} |")
    else:
        m.append(t["none"])
    m.append("")
    # 2. classes
    status = data.get("class_status", {})
    blk, _ = _levels(type_id)
    m += [f"## 2. {t['s_cls']}", "", t["s_cls_d"], "",
          f"| {t['th_class']} | {t['th_attr']} | {t['th_level']} | {t['th_found']} | {t['th_state']} |", "|---|---|---|---|---|"]
    for k in CLASSES:
        tags = " ".join(x for x in [t["front"] if k in FRONT else "", t["core_tag"] if k in blk else ""] if x)
        found = ", ".join(p["id"] for p in probs if k in _classes(p))
        nsus = sum(1 for s in data.get("suspicions", []) if k in _classes(s))
        if nsus:
            found = ", ".join(x for x in [found, f"{nsus} {t['sus']}"] if x)
        st = status.get(k, {})
        state = t.get(st.get("state", "checked"), st.get("state"))
        if st.get("note"):
            state += colon + st["note"]
        m.append(f"| {k} {names[k]} | {tags} | {t[start_level(type_id, k)]} | {md_cell(found or t['none'])} | {md_cell(state)} |")
    m.append("")
    # 3. problems
    m += [f"## 3. {t['s_prob']}", ""]
    for p in probs:
        meta = [t[p.get("severity", "minor")]] + [f"{k} {names.get(k, '')}" for k in _classes(p)]
        meta += [x for x in [p.get("type"), _when(p, fps, t), p.get("location"), t["maybe"] if p.get("may_be_intentional") else ""] if x]
        m += [f"### {p['id']}", "", f"**{p.get('label', '')}**", "", " · ".join(f"`{x}`" for x in meta), ""]
        figs = md_figs(figs_by.get(p["id"], []))
        if figs:
            m += [figs]
        if p.get("note"):
            m += [p["note"], ""]
        if p.get("why"):
            m += [f"*{t['why']}{colon}{p['why']}*", ""]
        opts = p.get("options", [])
        if opts:
            m += [f"| {t['th_opt']} | {t['th_plan']} | {t['th_effect']} | {t['th_cost']} | {t['th_dur']} | {t['th_side']} |",
                  "|---|---|---|---|---|---|"]
            for o in opts:
                code = md_cell(o.get("label") or o.get("code"))
                if o.get("recommended"):
                    code = f"**{code}** ✅ {t['rec']}"
                elif o.get("ask"):
                    code = f"{code} · {t['ask']}"
                m.append(f"| {code} | {md_cell(o.get('plan'))} | {md_cell(o.get('effect'))} | {md_cell(_cost(o, t))} "
                         f"| {_dur(o)} | {md_cell(o.get('side_effects'))} |")
            m.append("")
    # 4. plan
    recs = [(p, o) for p in probs for o in p.get("options", []) if o.get("recommended")]
    m += [f"## 4. {t['s_plan']}", "", t["s_plan_d"], ""]
    for i, s in enumerate(data.get("plan", []), 1):
        title, detail = (s.get("title"), s.get("detail", "")) if isinstance(s, dict) else (s, "")
        m.append(f"{i}. **{title}**" + (f" — {detail}" if detail else ""))
    if data.get("plan"):
        m.append("")
    if recs:
        m += [f"| {t['bundle']} | {t['th_cost']} |", "|---|---|"]
        m += [f"| **{p['id']}** {md_cell(p.get('short') or p.get('label'))} · {md_cell(o.get('plan'))} | {md_cell(_cost(o, t))} |"
              for p, o in recs]
        m += [f"| **{t['total']}** | **{rec_total}** |", ""]
    if data.get("needs"):
        m += [f"**{t['needs']}**", ""] + [f"- {n}" for n in data["needs"]] + [""]
    if recs:
        reply = ", ".join(f"{p['id']}-{o.get('code')}" for p, o in recs)
        m += [f"{t['reply']} `{reply}`", ""]
    # 5. scope
    m += [f"## 5. {t['s_scope']}", "", t["s_scope_d"], ""]
    groups = [(t["checked"], data.get("checked_notes") or data.get("checked", [])),
              (t["partly"], [f"{k}: {v}" for k, v in data.get("partly_checked", {}).items()]),
              (t["not_checked"], [f"{k}: {v}" for k, v in data.get("not_checked", {}).items()]),
              (t["blind"], data.get("blind_spots", [])),
              (t["notes"], data.get("notes", []))]
    for title, items in groups:
        if items:
            m += [f"**{title}**", ""] + [f"- {i}" for i in items] + [""]
    sus = _sorted_suspicions(data)
    if sus:
        m += [f"**{t['suspicions']}**", ""]
        for s, pick in zip(sus, sus_figs):
            fr = s.get("frames")
            ps = s.get("planned_severity")
            head = " · ".join(x for x in [" ".join(_classes(s)), f"f{fr[0]}–{fr[1]}" if fr and not isinstance(fr[0], list) else "",
                                          f"{t['if_confirmed']}{t[ps]}" if ps in SEVERITIES else ""] if x)
            m.append("- " + (f"`{head}` " if head else "") + str(s.get("what", "")))
            for src, cap in pick:
                m.append(f"  {md_img(src, cap)}")
            if s.get("why_not"):
                sep = "；" if lang == "zh" else "; "
                m.append(f"  {t['why_not']} {sep.join(s['why_not'])}")
        m.append("")
    dis = data.get("dismissed", [])
    if dis:
        m += [f"**{t['dismissed']}**", ""] + [f"- {d.get('source')}{colon}{d.get('reason')}" for d in dis] + [""]
    m += ["---", "", f"<sub>{t['footer']}</sub>", "", f"<sub>{t['html']}[{html_name}](<{html_name}>)</sub>", "",
          wm.md_footer(), ""]
    return "\n".join(m)


LOGO = ("<svg class=\"logo\" viewBox=\"0 0 32 32\" aria-hidden=\"true\"><rect x=\"2\" y=\"5\" width=\"28\" height=\"22\" rx=\"5\" "
        "fill=\"currentColor\"/><g fill=\"var(--bg)\"><rect x=\"5\" y=\"8\" width=\"3\" height=\"3\" rx=\".8\"/>"
        "<rect x=\"5\" y=\"14.5\" width=\"3\" height=\"3\" rx=\".8\"/><rect x=\"5\" y=\"21\" width=\"3\" height=\"3\" rx=\".8\"/>"
        "<rect x=\"24\" y=\"8\" width=\"3\" height=\"3\" rx=\".8\"/><rect x=\"24\" y=\"14.5\" width=\"3\" height=\"3\" rx=\".8\"/>"
        "<rect x=\"24\" y=\"21\" width=\"3\" height=\"3\" rx=\".8\"/></g>"
        "<path d=\"M11.5 16.2l3.2 3.2 6-6.6\" fill=\"none\" stroke=\"var(--bg)\" stroke-width=\"2.6\" "
        "stroke-linecap=\"round\" stroke-linejoin=\"round\"/></svg>")
BRAND_MARK = f"<span class=\"brandmark\">{LOGO}<b>FixSlop</b></span>"
# A faint repeated "JuneYaooo/fixslop" over the whole page, so a screenshot of any part still says where it came from.
_WM_SVG = ("<svg xmlns='http://www.w3.org/2000/svg' width='320' height='190'><text x='20' y='120' "
           "transform='rotate(-24 160 95)' font-family='system-ui,sans-serif' font-size='20' font-weight='700' "
           f"fill='%23808080'>{wm.MARK}</text></svg>")
WATERMARK = f"<div class=\"wm\" style=\"background-image:url(&quot;data:image/svg+xml,{_WM_SVG}&quot;)\"></div>"


def brand_bar(label: str) -> str:
    return (f"<div class=\"brandbar\">{BRAND_MARK}<span class=\"brandlabel\">{_e(label)}</span>"
            f"<a class=\"brandlink\" href=\"https://github.com/JuneYaooo/fixslop\">github.com/JuneYaooo/fixslop</a></div>")


FONTS = ""  # system fonts only: a local report opens offline and makes no outside requests

BRAND_CSS = """
.wm{position:fixed;inset:0;pointer-events:none;z-index:50;opacity:.07}
.brandbar{display:flex;align-items:center;gap:12px;padding:18px 0 0;flex-wrap:wrap}
.brandmark{display:inline-flex;align-items:center;gap:8px;color:var(--fg)}
.brandmark b{font-family:var(--f-display);font-size:18px;letter-spacing:-.01em}
.logo{width:28px;height:28px;color:var(--accent);flex:none}
.brandlabel{font-size:12px;color:var(--muted);border-left:1px solid var(--line);padding-left:12px;letter-spacing:.06em}
.brandlink{margin-left:auto;font-size:12px;color:var(--muted);text-decoration:none;font-family:var(--f-mono)}
.brandlink:hover{color:var(--accent)}
footer{display:flex;gap:14px;align-items:flex-start}footer .brandmark b{font-size:14px}footer .logo{width:20px;height:20px}
.hero{padding-top:8px}
.verdict,.stat,.panel,.card,.tl,.matrix-wrap{box-shadow:0 1px 2px rgba(16,24,40,.05),0 8px 24px -12px rgba(16,24,40,.12)}
.verdict{background:linear-gradient(160deg,var(--accent-soft),var(--surface) 60%)}
@media print{.wm{position:fixed;opacity:.09}.brandlink{display:none}}
"""

CSS = BRAND_CSS + """
.sus .muted{color:var(--muted);font-size:13px;margin:8px 0 2px}
:root{--bg:#f3f4f6;--surface:#fff;--surface-2:#eceef2;--fg:#15171c;--muted:#5d636e;--line:#d9dce2;
--accent:#a2672f;--accent-soft:#f3e6d8;--blocker:#d4383e;--blocker-soft:#fbe4e5;--major:#d27b12;--major-soft:#fbeedd;
--minor:#2f72cf;--minor-soft:#e2ecfa;--trivial:#8a8f98;--trivial-soft:#eceef1;--ok:#2f8f5b;--ok-soft:#e0f2e8;
--f-display:system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;--f-body:system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
--f-mono:ui-monospace,Menlo,Consolas,monospace;color-scheme:light}
@media (prefers-color-scheme:dark){:root{--bg:#111317;--surface:#1a1d23;--surface-2:#22262e;--fg:#e7e9ee;--muted:#9aa0ab;--line:#2e333c;
--accent:#d39a62;--accent-soft:#3a2b1d;--blocker:#f0656a;--blocker-soft:#3d1f22;--major:#f0a347;--major-soft:#3b2c17;
--minor:#6aa4f2;--minor-soft:#1c2a40;--trivial:#9aa0ab;--trivial-soft:#262a31;--ok:#5cc28a;--ok-soft:#173326;color-scheme:dark}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font-family:var(--f-body);font-size:15px;line-height:1.65;padding:0 max(16px,env(safe-area-inset-right,0px)) 64px max(16px,env(safe-area-inset-left,0px))}
img{max-width:100%}
.wrap{max-width:1120px;margin:0 auto;display:flex;flex-direction:column;gap:48px}
h1,h2,h3{text-wrap:balance;margin:0}
h2{font-family:var(--f-display);font-size:22px;display:flex;align-items:baseline;gap:12px}
h2 .n{font-family:var(--f-mono);font-size:13px;color:var(--accent)}
.sub{color:var(--muted);font-size:14px;margin:6px 0 0}
.mono{font-family:var(--f-mono);font-variant-numeric:tabular-nums}
section{display:flex;flex-direction:column;gap:18px}
.hero{display:grid;grid-template-columns:minmax(0,1.4fr) minmax(0,1fr);gap:32px;align-items:end}
.eyebrow{font-family:var(--f-mono);font-size:12px;letter-spacing:.12em;text-transform:uppercase;color:var(--muted)}
.hero h1{font-family:var(--f-display);font-size:clamp(30px,5vw,50px);line-height:1.05;margin:10px 0 14px;overflow-wrap:anywhere}
.specs{display:flex;flex-wrap:wrap;gap:6px 14px;color:var(--muted);font-size:13px}
.verdict{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:20px;display:flex;flex-direction:column;gap:10px}
.verdict .label{font-size:12px;color:var(--muted);letter-spacing:.08em}
.verdict .big{font-size:21px;font-weight:900;line-height:1.35}
.verdict .sub{margin:0}
.typechip{background:var(--accent-soft);color:var(--accent);border-radius:999px;padding:4px 12px;font-size:13px;font-weight:500;width:fit-content}
.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-top:-24px}
.stat{border-radius:12px;padding:14px 16px;background:var(--surface);border:1px solid var(--line);display:flex;flex-direction:column;gap:2px}
.stat b{font-family:var(--f-display);font-size:34px;line-height:1;font-variant-numeric:tabular-nums}
.stat small{color:var(--muted);font-size:12px}
.stat.blocker b{color:var(--blocker)}.stat.major b{color:var(--major)}.stat.money b{color:var(--accent)}
.stat.blocker{box-shadow:inset 0 3px 0 var(--blocker)}.stat.major{box-shadow:inset 0 3px 0 var(--major)}
.tl{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:18px;display:flex;flex-direction:column;gap:10px}
.tl-scroll{overflow-x:auto}.tl-inner{min-width:720px;display:flex;flex-direction:column;gap:8px;padding-top:30px}
.track{position:relative}.strip{display:block;width:100%;height:auto;border-radius:8px}
.marks{position:absolute;inset:0;pointer-events:none}
.mark{position:absolute;top:-6px;bottom:-6px;border-left:2px dashed var(--fg);opacity:.75}
.mark span{position:absolute;top:-22px;left:4px;white-space:nowrap;font-size:11px;font-family:var(--f-mono);background:var(--fg);color:var(--bg);padding:1px 6px;border-radius:4px}
.ruler{position:relative;height:18px;border-top:1px solid var(--line)}
.ruler i{position:absolute;top:0;font-style:normal;font-size:11px;color:var(--muted);font-family:var(--f-mono);transform:translateX(-50%)}
.lane{display:grid;grid-template-columns:170px minmax(0,1fr);gap:10px;align-items:center}
.lane .name{font-size:12.5px;display:flex;gap:6px;align-items:center;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bar-area{position:relative;height:22px;background:var(--surface-2);border-radius:6px}
.bar{position:absolute;top:3px;bottom:3px;border-radius:4px;min-width:8px}
.bar.blocker{background:var(--blocker)}.bar.major{background:var(--major)}.bar.minor{background:var(--minor)}.bar.trivial{background:var(--trivial)}
.bar:hover,.bar:focus-visible{outline:2px solid var(--fg);outline-offset:1px}
.dot{width:8px;height:8px;border-radius:50%;flex:none;display:inline-block}
.dot.blocker{background:var(--blocker)}.dot.major{background:var(--major)}.dot.minor{background:var(--minor)}.dot.trivial{background:var(--trivial)}
.legend{display:flex;flex-wrap:wrap;gap:16px;font-size:12px;color:var(--muted)}.legend span{display:inline-flex;gap:6px;align-items:center}
.matrix-wrap{overflow-x:auto;background:var(--surface);border:1px solid var(--line);border-radius:14px}
table{border-collapse:collapse;width:100%}.matrix{min-width:760px}
.matrix th,.matrix td{text-align:left;padding:11px 14px;border-bottom:1px solid var(--line);font-size:13.5px;vertical-align:middle}
.matrix th{font-size:12px;color:var(--muted);font-weight:500;background:var(--surface-2)}
.matrix tr:last-child td{border-bottom:0}.matrix tr.front td:first-child{box-shadow:inset 3px 0 0 var(--accent)}
.kcode{font-family:var(--f-mono);font-weight:600;color:var(--accent)}
.tag{display:inline-block;font-size:11.5px;border-radius:999px;padding:1px 9px;margin-right:4px}
.tag.front{background:var(--accent-soft);color:var(--accent)}.tag.core{background:var(--fg);color:var(--bg)}
.sev{display:inline-flex;align-items:center;gap:6px;font-size:12.5px}
.find{display:inline-block;font-family:var(--f-mono);font-size:12px;border-radius:6px;padding:2px 8px;margin:2px 4px 2px 0;text-decoration:none;color:var(--fg);background:var(--surface-2)}
.find.blocker{background:var(--blocker-soft);color:var(--blocker)}.find.major{background:var(--major-soft);color:var(--major)}.find.minor{background:var(--minor-soft);color:var(--minor)}
.none{color:var(--muted);font-size:12.5px}
.state{font-size:12.5px}.state.checked{color:var(--ok)}.state.partly{color:var(--major)}.state.not_checked{color:var(--blocker)}
.cards{display:flex;flex-direction:column;gap:22px}
.card{background:var(--surface);border:1px solid var(--line);border-radius:16px;overflow:hidden;scroll-margin-top:16px}
.card.blocker{border-top:4px solid var(--blocker)}.card.major{border-top:4px solid var(--major)}.card.minor{border-top:4px solid var(--minor)}.card.trivial{border-top:4px solid var(--trivial)}
.card-head{padding:18px 20px 0;display:flex;flex-direction:column;gap:8px}
.chips{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.pid{font-family:var(--f-mono);font-weight:600;font-size:14px}
.chip{font-size:12px;border-radius:6px;padding:2px 8px;background:var(--surface-2);color:var(--muted)}
.chip.sev-blocker{background:var(--blocker);color:#fff;font-weight:700}.chip.sev-major{background:var(--major);color:#fff;font-weight:700}
.chip.sev-minor{background:var(--minor);color:#fff;font-weight:700}.chip.sev-trivial{background:var(--trivial);color:#fff;font-weight:700}
.chip.k{background:var(--accent-soft);color:var(--accent);font-weight:500}
.card h3{font-size:19px;line-height:1.4}
.card-body{padding:16px 20px 20px;display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);gap:22px}
.figs{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:8px;align-content:start;min-width:0}
figure{margin:0;display:flex;flex-direction:column;gap:4px;min-width:0}
.figs img{width:100%;height:auto;display:block;border-radius:8px;border:1px solid var(--line)}
figcaption{font-size:12px;color:var(--muted)}
.facts{display:flex;flex-direction:column;gap:12px;min-width:0}.facts p{margin:0}
.why{font-size:13px;color:var(--muted);border-left:2px solid var(--line);padding-left:10px}
.opts-wrap{overflow-x:auto}.opts{min-width:520px}
.opts th,.opts td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);font-size:13px;vertical-align:top}
.opts th{font-size:11.5px;color:var(--muted);font-weight:500}
.opts tr.rec td{background:var(--ok-soft)}.opts tr.rec td:first-child{box-shadow:inset 3px 0 0 var(--ok)}
.code{font-family:var(--f-mono);font-weight:600;white-space:nowrap}
.rec-badge,.ask-badge{display:inline-block;font-size:11px;border-radius:4px;padding:0 6px;margin-left:4px}
.rec-badge{background:var(--ok);color:#fff}.ask-badge{background:var(--fg);color:var(--bg)}
.price{font-family:var(--f-mono);white-space:nowrap}.price.paid{color:var(--accent);font-weight:600}
.plan{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:16px}
.panel{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:18px 20px;display:flex;flex-direction:column;gap:12px;min-width:0}
.panel h3{font-size:16px}
.steps{margin:0;padding:0;list-style:none;display:flex;flex-direction:column;gap:12px;counter-reset:s}
.steps li{display:grid;grid-template-columns:28px minmax(0,1fr);gap:10px;counter-increment:s}
.steps li::before{content:counter(s);font-family:var(--f-display);font-weight:700;width:26px;height:26px;border-radius:50%;background:var(--fg);color:var(--bg);display:grid;place-items:center;font-size:13px}
.steps b{display:block}.steps span{color:var(--muted);font-size:13.5px}
.bundle td{padding:7px 0;border-bottom:1px solid var(--line);font-size:13.5px}.bundle td:last-child{text-align:right}
.bundle tr.total td{border-bottom:0;font-weight:700;font-size:15px}
.need{display:flex;flex-direction:column;gap:6px;font-size:13.5px}
.need code{font-family:var(--f-mono);font-size:12.5px;background:var(--surface-2);padding:1px 6px;border-radius:4px;overflow-wrap:anywhere}
.scope{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:14px}
.panel ul{margin:0;padding-left:18px;display:flex;flex-direction:column;gap:6px;font-size:13.5px}
.sus{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.4fr);gap:16px;align-items:start}
.sus img{width:100%;height:auto;border-radius:8px;border:1px solid var(--line)}
footer{color:var(--muted);font-size:12px;border-top:1px solid var(--line);padding-top:16px}
@media (max-width:820px){.hero,.card-body,.plan,.sus{grid-template-columns:minmax(0,1fr)}.stats{grid-template-columns:repeat(2,minmax(0,1fr));margin-top:0}.lane{grid-template-columns:110px minmax(0,1fr)}}
"""
