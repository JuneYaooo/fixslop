"""The four-part gate a finding must pass before it counts as a problem.

A finding in problems.json carries a `gate` record of what was actually checked:

    "gate": {
      "normal_view": true,        # seen at original size in normal playback (product defects: paused at original size)
      "precondition": "...",      # what makes the check apply: the line being spoken, the side-by-side image compared
      "perceived": true,          # for findings that start from a number: the effect was heard or seen, not only measured
      "review": "confirmed"       # a fresh agent that had not seen the conclusion pointed it out too
    }

Anything that fails is moved to `suspicions` with the reasons, so a guess never reaches the problem list.
"""

from __future__ import annotations

import json
from pathlib import Path

# Some checks only apply when something is true of the video: lip sync (S2) needs speech, and a
# continuity change (X types, K6) needs both sides compared at the same scale, side by side.

# These start from a measurement or a detector; a number alone is not a defect.
FROM_A_NUMBER = {"S9", "S10", "T5"}
REVIEWED = {"blocker", "major"}
LEFTOVER = {"X17"}  # X type, but not a continuity comparison

REASONS = {
    "zh": {
        "no_gate": "没有记录门槛检查",
        "normal_view": "没有在原尺寸、正常播放下确认看得出来",
        "zoomed": "只有放大才看得到，而且不在商品上",
        "speech": "没有确认这一段有台词或旁白，口型检查不适用",
        "side_by_side": "没有同尺寸并排对比图，判断不了前后不一致",
        "perceived": "只是数值或检测结果，没有确认听得出或看得出",
        "review": "没有经过新 Agent 独立复核确认",
        "unreviewed": "复核 Agent 开不出来，还没复核（不是被否定）",
    },
    "en": {
        "no_gate": "no gate record",
        "normal_view": "not confirmed visible at original size in normal playback",
        "zoomed": "only visible zoomed in, and not on the product",
        "speech": "not confirmed that there is speech here, so lip sync does not apply",
        "side_by_side": "no same-scale side-by-side image, so a change cannot be judged",
        "perceived": "only a number or detector hit, not confirmed audible or visible",
        "review": "not confirmed by a fresh agent's independent review",
        "unreviewed": "no fresh agent could be started, so not reviewed yet (not rejected)",
    },
}


def _classes(p: dict) -> set[str]:
    c = p.get("class")
    return set(c if isinstance(c, list) else [c] if c else [])


def check(p: dict) -> list[str]:
    """Reason codes this finding fails the gate on; empty means it counts as a problem."""
    g = p.get("gate")
    if not isinstance(g, dict):
        return ["no_gate"]
    fails = []
    classes = _classes(p)
    if g.get("normal_view") is not True:
        fails.append("normal_view")
    if p.get("visibility") == "zoomed" and "K2" not in classes:
        fails.append("zoomed")
    typ = str(p.get("type") or "")
    if typ == "S2" and not g.get("precondition"):
        fails.append("speech")
    if typ in LEFTOVER:
        pass  # leftover human parts in a species swap are seen in one frame; nothing is compared across shots
    elif (typ.startswith("X") or "K6" in classes) and not (g.get("precondition") and p.get("evidence")):
        fails.append("side_by_side")  # continuity: the same-scale side-by-side image must be in `evidence`
    if p.get("type") in FROM_A_NUMBER and g.get("perceived") is not True:
        fails.append("perceived")
    if p.get("severity") in REVIEWED and g.get("review") != "confirmed":
        fails.append("unreviewed" if g.get("review") == "unavailable" else "review")
    return list(dict.fromkeys(fails))


def apply(data: dict, lang: str = "zh") -> tuple[dict, list[tuple[str, list[str]]]]:
    """Split problems into those that pass and suspicions; returns the new data and what moved."""
    words = REASONS.get(lang, REASONS["en"])
    kept, moved = [], []
    sus = list(data.get("suspicions", []))
    for p in data.get("problems", []):
        fails = check(p)
        if not fails:
            kept.append(p)
            continue
        reasons = [words[f] for f in fails]
        moved.append((p.get("id", "?"), reasons))
        sus.append({**{k: p[k] for k in ("id", "type", "class", "shot", "frames", "seconds", "box", "evidence",
                                         "evidence_frame", "note") if k in p},
                    **({"planned_severity": p["severity"]} if p.get("severity") else {}),
                    "what": p.get("label") or p.get("short") or "",
                    "why_not": reasons})
    return {**data, "problems": kept, "suspicions": sus}, moved


def gate_file(problems_json: str | Path, lang: str | None = None, write: bool = False) -> list[tuple[str, list[str]]]:
    """What fails the gate; with `write`, move those findings into `suspicions` in the file."""
    path = Path(problems_json)
    data = json.loads(path.read_text(encoding="utf-8"))
    new, moved = apply(data, (lang or data.get("lang") or "zh").lower())
    if write and moved:
        path.write_text(json.dumps(new, indent=2, ensure_ascii=False), encoding="utf-8")
    return moved
