"""Acceptance report: what was repaired, before and after, and the proof — verify's checks and the
blind review. Reads accept.json, which points at problems.json and edits.json; the verify result and
the blind-review keys are read from their own files, so the page cannot claim more than they say.

Static files only (acceptance.html, acceptance.md + acceptance_files/), like the check report."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from PIL import Image

from .report import BRAND_MARK, CSS, FONTS, WATERMARK, _draw_box, _e, _zoom_box, brand_bar, md_cell, md_figs, md_img
from . import watermark as wm
from .timeline import extract_frames

L = {
    "zh": {
        "kind": "验收报告", "title": "验收报告", "verdict": "结论",
        "ok": "可以交付", "ok_notes": "可以交付（有提醒）", "not_ok": "不能交付",
        "fixed": "修好的问题", "cost": "付费重画，占整条重抽", "unpriced": "另有其他花费", "dur": "时长变化", "kept": "没改的帧逐帧一致",
        "s_fix": "修了什么", "s_fix_d": "每个问题：修复前后对比、用了什么方案、盲评结论。",
        "before": "修复前", "after": "修复后", "full": "整帧（红框是放大的位置）",
        "plan": "方案", "price": "花费", "free": "免费",
        "blind": "盲评", "blind_ok": "盲评选了修复版", "blind_bad": "盲评选了原片",
        "blind_how": "原片和修复版随机标成 X、Y，交给没参与修复的新 Agent，问哪个更好、有没有新瑕疵。",
        "picked": "选了", "is_repair": "（修复版）", "is_orig": "（原片）", "flaws": "新瑕疵", "none": "没有",
        "sheet": "盲评用的对比图",
        "s_ver": "校验", "s_ver_d": "fixslop verify 逐帧比对原片和修复版，下面是它的结果。",
        "pass": "通过", "fail": "不通过", "not_checked": "校验证明不了的事",
        "checks": {"kept_frames": "没改的帧和原片逐帧一致", "outside_mask_unchanged": "改动段遮罩外的像素不变",
                   "protected_region": "保护区域（花字、字幕）不变", "audio_identical": "音频和原片一致",
                   "audio_follows_edits": "音频跟着剪辑走", "audio_matches_file": "音频是指定的新音轨",
                   "frame_count": "帧数", "master_timing": "母版帧数和显示时间戳",
                   "delivery_timing": "交付版解码帧数和显示时间戳"},
        "nc": {"whether the repair looks right": "改过的地方好不好看：靠上面的盲评",
               "whether cuts land on the beat": "剪切点是否卡在节拍或句间：要人听一遍"},
        "s_left": "没修的和剩余风险", "left": "没修的问题", "risks": "剩余风险",
        "files": "交付文件", "th_check": "检查", "th_range": "帧", "th_n": "结果",
        "html": "网页版：",
        "footer": "由 JuneYaooo/fixslop 生成。帧号从 0 开始。校验结果来自 fixslop verify 的输出，盲评结论来自盲评答案文件。",
    },
    "en": {
        "kind": "Acceptance report", "title": "acceptance report", "verdict": "Verdict",
        "ok": "ready to deliver", "ok_notes": "ready to deliver, with notes", "not_ok": "not ready to deliver",
        "fixed": "problems fixed", "cost": "paid repaint, share of a full re-roll", "unpriced": "plus other costs", "dur": "length change", "kept": "untouched frames identical",
        "s_fix": "What was repaired", "s_fix_d": "Per problem: before and after, the repair used, and the blind review.",
        "before": "Before", "after": "After", "full": "Whole frame (red box marks the zoom)",
        "plan": "Repair", "price": "Cost", "free": "free",
        "blind": "Blind review", "blind_ok": "blind review picked the repair", "blind_bad": "blind review picked the original",
        "blind_how": "The original and the repair were labelled X and Y at random and shown to a fresh agent that had not seen the repair.",
        "picked": "Picked", "is_repair": " (the repair)", "is_orig": " (the original)", "flaws": "New flaws", "none": "none",
        "sheet": "Blind review sheet",
        "s_ver": "Verification", "s_ver_d": "fixslop verify compares the repair with the original frame by frame.",
        "pass": "passed", "fail": "failed", "not_checked": "What verification cannot show",
        "checks": {"kept_frames": "Untouched frames identical to the original", "outside_mask_unchanged": "Pixels outside the mask unchanged",
                   "protected_region": "Protected regions (captions, text) unchanged", "audio_identical": "Audio identical to the original",
                   "audio_follows_edits": "Audio follows the edits", "audio_matches_file": "Audio is the given new track",
                   "frame_count": "Frame count", "master_timing": "Master frame count and presentation timestamps",
                   "delivery_timing": "Decoded delivery frame count and presentation timestamps"},
        "nc": {"whether the repair looks right": "Whether the repair looks right: see the blind review above",
               "whether cuts land on the beat": "Whether cuts land on the beat or between lines: needs a listen"},
        "s_left": "Not repaired, and remaining risks", "left": "Not repaired", "risks": "Remaining risks",
        "files": "Delivered files", "th_check": "Check", "th_range": "Frames", "th_n": "Result",
        "html": "Web version: ",
        "footer": "Made by JuneYaooo/fixslop. Frame numbers start at 0. Verification comes from fixslop verify's output; blind-review results from the answer key.",
    },
}


def _resolve(base: Path, p: str | None) -> Path | None:
    if not p:
        return None
    q = Path(p)
    return q if q.is_absolute() else base / q


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _out_frame(render: dict | None, n: int) -> int:
    """Where source frame n lands in the master, from render.json's segments. Cuts and re-timed
    segments shift frame numbers, so the same number would show a different moment."""
    if not render:
        return n
    best = None
    for s in render.get("segments", []):
        rng = s.get("covers") or s.get("src")
        out = s.get("out")
        if not rng or not out:
            continue
        a, b = rng
        if a <= n <= b:
            span_in, span_out = b - a, out[1] - out[0]
            return out[0] + (round((n - a) * span_out / span_in) if span_in else 0)
        # n was cut: fall back to the frame where the kept footage meets the cut
        d = a - n if n < a else n - b
        if best is None or d < best[0]:
            best = (d, out[0] if n < a else out[1])
    return best[1] if best else n


def _compare(pid: str, n: int, m: int, box, source: Path, repaired: Path, assets: Path) -> list[tuple[str, str]]:
    tmp = assets / "_tmp"
    out = []
    full = Image.open(extract_frames(source, [n], 520, tmp / "f")[n]).convert("RGB")
    if box:
        _draw_box(full, box, 4)
    wm.save(full, assets / f"{pid}_full.jpg", 88)
    out.append((f"{assets.name}/{pid}_full.jpg", "full"))
    zb = _zoom_box(box) if box and not isinstance(box[0], list) and box[2] * box[3] < 0.5 else None
    for tag, video, k in (("before", source, n), ("after", repaired, m)):
        im = Image.open(extract_frames(video, [k], 720, tmp / tag, zb)[k]).convert("RGB")
        wm.save(im, assets / f"{pid}_{tag}.jpg", 90)
        out.append((f"{assets.name}/{pid}_{tag}.jpg", tag))
    shutil.rmtree(tmp, ignore_errors=True)
    return out


def _blind(rep: dict, base: Path) -> dict | None:
    b = rep.get("blind")
    if not b:
        return None
    sheet = _resolve(base, b.get("sheet"))
    from .blind import key_path as _key_path
    kp = next((k for k in (_key_path(sheet), sheet.with_suffix(".key.json")) if k.exists()), None) if sheet else None
    key = json.loads(kp.read_text(encoding="utf-8")) if kp else {}
    picked = str(b.get("picked") or "").upper()
    return {"sheet": sheet, "picked": picked, "is": key.get(picked), "new_flaws": b.get("new_flaws") or "",
            "comment": b.get("comment") or ""}


def _master_hash(master: Path) -> str | None:
    """The master's sha256 as render recorded it (cheap), else hashed from the file."""
    rj = master.with_suffix(".render.json")
    if rj.exists():
        try:
            return json.loads(rj.read_text(encoding="utf-8"))["master"]["sha256"]
        except (KeyError, TypeError, ValueError):
            pass
    from .media import sha256_file
    return sha256_file(master) if master.exists() else None


def check_accept(accept_json: str | Path) -> tuple[list[str], list[str]]:
    """(blockers, notes). Only two things block delivery: verify ran on this master and failed, or the
    blind review picked the original. Anything not yet checked is a note that says what to run."""
    aj = Path(accept_json)
    base = aj.parent
    acc = json.loads(aj.read_text(encoding="utf-8"))
    edits_path = _resolve(base, acc.get("edits", "edits.json"))
    edits = json.loads(edits_path.read_text(encoding="utf-8"))
    master = _resolve(edits_path.parent, edits.get("output"))  # edits.json paths are relative to edits.json
    vj = master.with_suffix(".verify.json") if master else None
    block, notes = [], []
    if not vj or not vj.exists():
        notes.append("no verify result yet: run fixslop verify")
    else:
        v = json.loads(vj.read_text(encoding="utf-8"))
        stale = v.get("master_sha256") and v["master_sha256"] != _master_hash(master)
        if stale:
            notes.append("verify ran on an earlier render of the master: run fixslop verify again")
        elif not v.get("passed"):
            block.append("verify failed")
    for r in acc.get("repairs", []):
        b = _blind(r, base)
        if not b:
            notes.append(f"{r.get('id')}: no blind review recorded")
        elif b["is"] == "original":
            block.append(f"{r.get('id')}: blind review picked the original")
        elif b["is"] != "repaired":
            notes.append(f"{r.get('id')}: blind answer key not found, so the pick is unconfirmed")
    return block, notes


def build_accept(accept_json: str | Path, out: str | Path | None = None, lang: str | None = None) -> Path:
    aj = Path(accept_json)
    base = aj.parent
    acc = json.loads(aj.read_text(encoding="utf-8"))
    problems = json.loads(_resolve(base, acc.get("problems", "problems.json")).read_text(encoding="utf-8"))
    edits_path = _resolve(base, acc.get("edits", "edits.json"))
    edits = json.loads(edits_path.read_text(encoding="utf-8"))
    ebase = edits_path.parent
    lang = (lang or problems.get("lang") or "zh").lower()
    t = L.get(lang, L["en"])
    source = _resolve(ebase, edits.get("source"))
    master = _resolve(ebase, edits.get("output"))
    delivery = _resolve(ebase, edits.get("delivery"))
    vj = master.with_suffix(".verify.json")
    verify = json.loads(vj.read_text(encoding="utf-8")) if vj.exists() else {"passed": False, "checks": []}
    by_id = {p.get("id"): p for p in problems.get("problems", [])}
    blockers, notes = check_accept(aj)
    reasons = blockers + notes
    ok = not blockers
    ok_text = t["not_ok"] if not ok else t["ok_notes"] if notes else t["ok"]
    render_rec = _read_json(master.with_suffix(".render.json")) if master else None

    out = Path(out) if out else base / "acceptance.html"
    assets = out.parent / (out.stem + "_files")
    shutil.rmtree(assets, ignore_errors=True)
    assets.mkdir(parents=True, exist_ok=True)

    repairs = acc.get("repairs", [])
    from .report import regen_text, share
    clip_s = float(problems.get("seconds") or 0) or None
    if not clip_s and source and Path(source).exists():
        try:
            from .media import probe
            clip_s = probe(source).duration
        except Exception:
            clip_s = None
    regen_s = sum(float(r.get("regen_s") or 0) for r in repairs)
    cost_big = (share(regen_s, clip_s) or regen_text(regen_s, None, lang)) if regen_s else t["free"]
    other = any(r.get("cost") for r in repairs)
    dur = float(verify.get("duration_change_s") or 0)
    name = Path(problems.get("video") or (source.name if source else "")).name
    h = [f"<!doctype html><html lang=\"{lang}\"><head><meta charset=\"utf-8\">{wm.html_head()}"
         f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
         f"<title>{_e(Path(name).stem)} {t['title']}</title>{FONTS}<style>{CSS}{ACCEPT_CSS}</style></head><body>"
         f"{WATERMARK}<div class=\"wrap\">{brand_bar(t['kind'])}"]
    status = f"<span class=\"status {'bad' if not ok else 'warn' if notes else 'ok'}\">{ok_text}</span>"
    verdict = acc.get("verdict") or ""
    h.append(f"<header class=\"hero\"><div><h1>{_e(name)}</h1><div class=\"specs mono\">"
             f"<span>{_e(problems.get('video_type', ''))}</span></div></div>"
             f"<div class=\"verdict\">{status}<div class=\"label\">{t['verdict']}</div>"
             f"<div class=\"big\">{_e(verdict)}</div>"
             + "".join(f"<div class=\"sub bad-why\">{_e(r)}</div>" for r in blockers)
             + "".join(f"<div class=\"sub note-why\">{_e(r)}</div>" for r in notes) + "</div></header>")
    h.append("<div class=\"stats\">"
             f"<div class=\"stat okk\"><b>{len(repairs)}</b><small>{t['fixed']}</small></div>"
             f"<div class=\"stat okk\"><b class=\"mono\">{_e(verify.get('kept_frames_identical', '–'))}</b><small>{t['kept']}</small></div>"
             f"<div class=\"stat\"><b class=\"mono\">{dur:+.1f} s</b><small>{t['dur']}</small></div>"
             f"<div class=\"stat money\"><b class=\"mono\">{_e(cost_big)}</b><small>{t['cost']}"
             + (f" · {t['unpriced']}" if other else "") + "</small></div></div>")

    colon = "：" if lang == "zh" else ": "
    md = [wm.md_head(), "", f"# {name} · {t['kind']}", ""]
    if problems.get("video_type"):
        md += [f"`{problems['video_type']}`", ""]
    md += [f"> **{'❌' if not ok else '⚠️' if notes else '✅'} {ok_text}** — {verdict}"] + [f"> - {r}" for r in reasons] + [""]
    md += [f"| {t['fixed']} | {t['kept']} | {t['dur']} | {t['cost']} |", "|---|---|---|---|",
           f"| {len(repairs)} | {verify.get('kept_frames_identical', '–')} | {dur:+.1f} s | {cost_big}{(' · ' + t['unpriced']) if other else ''} |", "",
           f"## 1. {t['s_fix']}", "", t["s_fix_d"], ""]
    h.append(f"<section><div><h2><span class=\"n\">01</span>{t['s_fix']}</h2><p class=\"sub\">{t['s_fix_d']}</p></div><div class=\"cards\">")
    for r in repairs:
        pid = r.get("id")
        p = by_id.get(pid, {})
        sev = p.get("severity", "minor")
        n = next((x for x in (r.get("frame"), p.get("evidence_frame")) if x is not None), None)
        if n is None and p.get("frames"):
            fr = p["frames"][0] if isinstance(p["frames"][0], list) else p["frames"]
            n = (fr[0] + fr[1]) // 2
        m = r.get("repaired_frame")
        if n is not None and m is None:
            m = _out_frame(render_rec, int(n))
        figs = (_compare(pid, int(n), int(m), r.get("box", p.get("box")), source, master, assets)
                if n is not None and source and master.exists() else [])
        cap = {"full": t["full"], "before": t["before"], "after": t["after"]}
        fig_html = "".join(f"<figure class=\"{tag}\"><img src=\"{_e(src)}\" alt=\"{_e(cap[tag])}\" loading=\"lazy\">"
                           f"<figcaption>{_e(cap[tag])}{' · f' + str(m if tag == 'after' else n) if tag != 'full' else ''}</figcaption></figure>"
                           for src, tag in figs)
        b = _blind(r, base)
        blind_html = ""
        if b:
            good = b["is"] == "repaired"
            sheet_html = ""
            if b["sheet"] and b["sheet"].exists():
                # the reviewer saw the unmarked sheet; only the copy in the report is marked
                wm.mark_file(b["sheet"], assets / f"{pid}_blind.jpg")
                sheet_html = (f"<details><summary>{t['sheet']}</summary><img src=\"{assets.name}/{pid}_blind.jpg\" "
                              f"alt=\"{_e(t['sheet'])}\" loading=\"lazy\"></details>")
            which = t["is_repair"] if good else t["is_orig"] if b["is"] == "original" else ""
            blind_html = (f"<div class=\"blindbox {'ok' if good else 'bad'}\"><b>{t['blind_ok'] if good else t['blind_bad']}</b>"
                          f"<p class=\"muted\">{t['blind_how']}</p>"
                          f"<p>{t['picked']} {_e(b['picked'])}{which} · {t['flaws']}：{_e(b['new_flaws'] or t['none'])}</p>"
                          + (f"<p class=\"quote\">{_e(b['comment'])}</p>" if b["comment"] else "") + sheet_html + "</div>")
        price = r.get("cost") or (regen_text(float(r["regen_s"]), clip_s, lang) if r.get("regen_s") else t["free"])
        md += [f"### {pid}", "", f"**{p.get('label', '')}**", ""]
        figs_md = md_figs([(src, cap[tag] + (f" · f{m if tag == 'after' else n}" if tag != "full" else "")) for src, tag in figs])
        if figs_md:
            md += [figs_md]
        md += [f"| {t['plan']} | {t['price']} |", "|---|---|", f"| {md_cell(r.get('plan', ''))} | {price} |", ""]
        if b:
            good = b["is"] == "repaired"
            which = t["is_repair"] if good else t["is_orig"] if b["is"] == "original" else ""
            md += [f"**{t['blind']}{colon}{'✅' if good else '❌'} {t['blind_ok'] if good else t['blind_bad']}**", "",
                   f"<sub>{t['blind_how']}</sub>", "",
                   f"- {t['picked']} {b['picked']}{which}",
                   f"- {t['flaws']}{colon}{b['new_flaws'] or t['none']}"]
            if b["comment"]:
                md += ["", f"> {b['comment']}"]
            if b["sheet"] and b["sheet"].exists():
                md += ["", f"<details><summary>{t['sheet']}</summary>", "", md_img(f"{assets.name}/{pid}_blind.jpg", t["sheet"]),
                       "", "</details>"]
            md.append("")
        h.append(f"<article class=\"card {sev}\" id=\"{_e(pid)}\"><div class=\"card-head\"><div class=\"chips\">"
                 f"<span class=\"pid\">{_e(pid)}</span><span class=\"chip sev-{sev}\">{_e(p.get('short', ''))}</span></div>"
                 f"<h3>{_e(p.get('label', ''))}</h3></div><div class=\"ba\">{fig_html}</div>"
                 f"<div class=\"card-foot\"><table class=\"kv\"><tr><th>{t['plan']}</th><td>{_e(r.get('plan', ''))}</td></tr>"
                 f"<tr><th>{t['price']}</th><td class=\"price{'' if price == t['free'] else ' paid'}\">{_e(price)}</td></tr></table>{blind_html}</div></article>")
    h.append("</div></section>")

    md += [f"## 2. {t['s_ver']}", "", t["s_ver_d"], "",
           f"| {t['th_check']} | {t['th_range']} | {t['th_n']} | |", "|---|---|---|---|"]
    rows = []
    for c in verify.get("checks", []):
        label = t["checks"].get(c.get("check"), c.get("check"))
        detail = f"{c['identical']}/{c['frames']}" if "identical" in c and "frames" in c else ""
        if "observed" in c:
            detail = f"{c['observed']}/{c['frames']}"
        rng = c.get("out") or c.get("covers")
        where = f"f{rng[0]}–{rng[1]}" if rng else ""
        rows.append(f"<tr><td>{_e(label)}</td><td class=\"mono\">{_e(where)}</td><td class=\"mono\">{_e(detail)}</td>"
                    f"<td class=\"res {'ok' if c.get('passed') else 'bad'}\">{t['pass'] if c.get('passed') else t['fail']}</td></tr>")
        md.append(f"| {md_cell(label)} | {where} | {detail} | {'✅ ' + t['pass'] if c.get('passed') else '❌ ' + t['fail']} |")
    md.append("")
    nc = []
    for item in verify.get("not_checked", []):
        nc.append(next((v for k, v in t["nc"].items() if item.startswith(k)), item))
    h.append(f"<section><div><h2><span class=\"n\">02</span>{t['s_ver']}</h2><p class=\"sub\">{t['s_ver_d']}</p></div>"
             f"<div class=\"matrix-wrap\"><table class=\"matrix\"><tbody>{''.join(rows)}</tbody></table></div>"
             + (f"<div class=\"panel\"><h3>{t['not_checked']}</h3><ul>" + "".join(f"<li>{_e(x)}</li>" for x in nc) + "</ul></div>" if nc else "")
             + "</section>")

    if nc:
        md += [f"**{t['not_checked']}**", ""] + [f"- {x}" for x in nc] + [""]
    left, risks = acc.get("not_fixed", []), acc.get("risks", [])
    files = [f for f in (delivery, master) if f]
    md += [f"## 3. {t['s_left']}", ""]
    if left:
        md += [f"**{t['left']}**", ""] + [f"- **{x.get('id')}** {x.get('why')}" if isinstance(x, dict) else f"- {x}"
                                          for x in left] + [""]
    if risks:
        md += [f"**{t['risks']}**", ""] + [f"- {x}" for x in risks] + [""]
    md += [f"**{t['files']}**", ""] + [f"- `{f.name}`" for f in files] + [""]
    md += ["---", "", f"<sub>{t['footer']}</sub>", "", f"<sub>{t['html']}[{out.name}](<{out.name}>)</sub>", "",
           wm.md_footer(), ""]
    out.with_suffix(".md").write_text("\n".join(md), encoding="utf-8")
    h.append(f"<section><div><h2><span class=\"n\">03</span>{t['s_left']}</h2></div><div class=\"scope\">")
    if left:
        h.append(f"<div class=\"panel\"><h3>{t['left']}</h3><ul>" + "".join(
            f"<li><b class=\"mono\">{_e(x.get('id'))}</b> {_e(x.get('why'))}</li>" if isinstance(x, dict) else f"<li>{_e(x)}</li>"
            for x in left) + "</ul></div>")
    if risks:
        h.append(f"<div class=\"panel\"><h3>{t['risks']}</h3><ul>" + "".join(f"<li>{_e(x)}</li>" for x in risks) + "</ul></div>")
    h.append(f"<div class=\"panel\"><h3>{t['files']}</h3><ul>" + "".join(f"<li class=\"mono\">{_e(f.name)}</li>" for f in files)
             + "</ul></div></div></section>")
    h.append(f"<footer>{BRAND_MARK}<span>{t['footer']}{wm.zw_encode()}</span></footer></div></body></html>")
    out.write_text("".join(h), encoding="utf-8")
    return out


ACCEPT_CSS = """
.status{display:inline-block;width:fit-content;border-radius:999px;padding:4px 14px;font-weight:700;font-size:13px}
.status.ok{background:var(--ok);color:#fff}.status.bad{background:var(--blocker);color:#fff}
.status.warn{background:var(--major,#b7791f);color:#fff}
.bad-why{color:var(--blocker)}.note-why{color:var(--muted)}
.stat.okk b{color:var(--ok)}.stat.okk{box-shadow:inset 0 3px 0 var(--ok),0 8px 24px -12px rgba(16,24,40,.12)}
.ba{display:grid;grid-template-columns:minmax(0,.8fr) minmax(0,1fr) minmax(0,1fr);gap:12px;padding:16px 20px 0;align-items:start}
.ba img{width:100%;height:auto;display:block;border-radius:10px;border:1px solid var(--line)}
.ba figcaption{font-size:13px;font-weight:600;color:var(--fg)}
.ba figure.before figcaption{color:var(--blocker)}.ba figure.after figcaption{color:var(--ok)}
.card-foot{padding:16px 20px 20px;display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.3fr);gap:20px;align-items:start}
.kv th{text-align:left;font-size:12px;color:var(--muted);font-weight:500;padding:6px 14px 6px 0;vertical-align:top;white-space:nowrap}
.kv td{font-size:14px;padding:6px 0}
.blindbox{border-radius:12px;padding:14px 16px;display:flex;flex-direction:column;gap:6px;font-size:14px}
.blindbox.ok{background:var(--ok-soft);box-shadow:inset 3px 0 0 var(--ok)}.blindbox.bad{background:var(--blocker-soft);box-shadow:inset 3px 0 0 var(--blocker)}
.blindbox p{margin:0}.blindbox .muted{color:var(--muted);font-size:12.5px}
.quote{border-left:2px solid var(--line);padding-left:10px;font-style:italic}
details summary{cursor:pointer;font-size:12.5px;color:var(--muted)}details img{margin-top:8px;border-radius:8px;width:100%}
.res.ok{color:var(--ok);font-weight:700}.res.bad{color:var(--blocker);font-weight:700}
@media (max-width:820px){.ba,.card-foot{grid-template-columns:minmax(0,1fr)}}
"""
