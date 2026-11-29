"""Answer keys for the real-video test set, and scoring a FixSlop run against them.

Two labelers (A, B) label each video independently and exhaustively (protocol: LABELING.md next to the labels).

    python evals/testset.py merge <testset_dir>          # labels/<ID>_A.json + _B.json -> keys/<ID>.json (agreed / only_A / only_B)
    python evals/testset.py score <testset_dir> <ID> <problems.json>   # recall by severity against the key, extras

A finding matches another when their frame ranges overlap (with a little slack) and they are about the same thing:
the same problem class (K), or overlapping boxes. Each finding is matched at most once. The key is
`agreed` (both labelers) plus `adjudicated` single-labeler findings that a third look confirmed (`verdicts`).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

SEVERITIES = ["blocker", "major", "minor", "trivial"]
SLACK = 6  # frames


def _flat(x) -> list:
    return [v for e in x for v in _flat(e)] if isinstance(x, (list, tuple)) else [x]


def _range(f: dict) -> tuple[int, int]:
    """First and last frame; `frames` may be [a, b] or a list of ranges."""
    fr = [v for v in _flat(f.get("frames") or []) if isinstance(v, (int, float))] or [0]
    return int(min(fr)), int(max(fr))


def _boxes(b) -> list:
    """`box` may be one [x, y, w, h] or a list of them."""
    if not b:
        return []
    return [b] if not isinstance(b[0], (list, tuple)) else [x for x in b if x and len(x) == 4]


def _overlap(a: dict, b: dict) -> bool:
    (a0, a1), (b0, b1) = _range(a), _range(b)
    return a0 - SLACK <= b1 and b0 - SLACK <= a1


def _iou(a, b) -> float:
    return max((_iou1(x, y) for x in _boxes(a) for y in _boxes(b)), default=0.0)


def _iou1(a, b) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    iw = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    ih = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = iw * ih
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _ks(f: dict) -> set[str]:
    k = f.get("k") or f.get("class")
    return set(k if isinstance(k, list) else [k] if k else [])


def same(a: dict, b: dict) -> float:
    """Match score (0 = no match)."""
    if not _overlap(a, b):
        return 0.0
    score = 0.0
    if _ks(a) & _ks(b):
        score += 1.0
    if (a.get("check_id") or a.get("type")) == (b.get("check_id") or b.get("type")):
        score += 0.5
    iou = _iou(a.get("box"), b.get("box"))
    if iou > 0.05:
        score += 1.0 + iou
    if a.get("box") is None or b.get("box") is None:
        score += 0.25  # whole-frame findings: frames and class have to carry it
    (a0, a1), (b0, b1) = _range(a), _range(b)
    inter = min(a1, b1) - max(a0, b0) + 1
    span = max(a1, b1) - min(a0, b0) + 1
    if (abs(a0 - b0) <= SLACK and abs(a1 - b1) <= SLACK) or inter / span >= 0.5:
        score += 0.75  # the same moment, however each labeler filed it (K5 vs K6 is often a judgement call)
    return score if score >= 1.0 else 0.0


def match(xs: list[dict], ys: list[dict]) -> tuple[list[tuple[dict, dict]], list[dict], list[dict]]:
    pairs = sorted(((same(x, y), i, j) for i, x in enumerate(xs) for j, y in enumerate(ys)), reverse=True)
    used_x, used_y, matched = set(), set(), []
    for s, i, j in pairs:
        if s <= 0 or i in used_x or j in used_y:
            continue
        used_x.add(i)
        used_y.add(j)
        matched.append((xs[i], ys[j]))
    return matched, [x for i, x in enumerate(xs) if i not in used_x], [y for j, y in enumerate(ys) if j not in used_y]


def _sev(*fs: dict) -> str:
    """The milder of the labelers' severities: a key item is only as severe as both agree."""
    idx = [SEVERITIES.index(f["severity"]) for f in fs if f.get("severity") in SEVERITIES]
    return SEVERITIES[max(idx)] if idx else "minor"


def merge(root: Path) -> dict:
    out = root / "keys"
    out.mkdir(exist_ok=True)
    summary = {}
    for a_path in sorted((root / "labels").glob("*_A.json")):
        vid = a_path.name.split("_")[0]
        b_path = root / "labels" / f"{vid}_B.json"
        if not b_path.exists():
            continue
        A = json.loads(a_path.read_text(encoding="utf-8"))
        B = json.loads(b_path.read_text(encoding="utf-8"))
        pairs, only_a, only_b = match(A.get("findings", []), B.get("findings", []))
        verdict_file = root / "keys" / f"{vid}.verdicts.json"
        verdicts = json.loads(verdict_file.read_text(encoding="utf-8")) if verdict_file.exists() else {}
        qmap_file = root / "keys" / f"{vid}.qmap.json"   # adjudicators see neutral ids, not which labeler said it
        if qmap_file.exists():
            qmap = json.loads(qmap_file.read_text(encoding="utf-8"))
            verdicts = {qmap.get(k, k): v for k, v in verdicts.items()}
        agreed = [{"id": f"{vid}-K{i + 1:02d}", "frames": [min(_range(a)[0], _range(b)[0]), max(_range(a)[1], _range(b)[1])],
                   "box": a.get("box") or b.get("box"), "k": sorted(_ks(a) | _ks(b)),
                   "check_id": a.get("check_id"), "severity": _sev(a, b), "what": a.get("what"),
                   "also": b.get("what"), "from": [a.get("id"), b.get("id")]} for i, (a, b) in enumerate(pairs)]
        adjudicated = []
        for f in only_a + only_b:
            v = verdicts.get(f.get("id"))
            if v and v.get("real"):
                adjudicated.append({"id": f"{vid}-J{len(adjudicated) + 1:02d}", "frames": list(_range(f)),
                                    "box": f.get("box"), "k": sorted(_ks(f)), "check_id": f.get("check_id"),
                                    "severity": v.get("severity") or f.get("severity"), "what": f.get("what"),
                                    "from": [f.get("id")]})
        key = {"video": vid, "content_type": [A.get("content_type"), B.get("content_type")],
               "style": [A.get("style"), B.get("style")], "made_by": sorted(set(A.get("made_by", [])) | set(B.get("made_by", []))),
               "agreed": agreed, "adjudicated": adjudicated,
               "only_A": [f for f in only_a if f.get("id") not in verdicts],
               "only_B": [f for f in only_b if f.get("id") not in verdicts],
               "rejected": [f for f in only_a + only_b if f.get("id") in verdicts and not verdicts[f["id"]].get("real")]}
        (out / f"{vid}.json").write_text(json.dumps(key, indent=2, ensure_ascii=False), encoding="utf-8")
        summary[vid] = {"A": len(A.get("findings", [])), "B": len(B.get("findings", [])), "agreed": len(agreed),
                        "only_A": len(key["only_A"]), "only_B": len(key["only_B"]), "adjudicated": len(adjudicated)}
    return summary


def score(root: Path, vid: str, problems_json: Path) -> dict:
    key = json.loads((root / "keys" / f"{vid}.json").read_text(encoding="utf-8"))
    items = key["agreed"] + key["adjudicated"]
    run = json.loads(problems_json.read_text(encoding="utf-8"))
    found = run.get("problems", [])
    pairs, missed, extra = match(items, found)
    by = {s: {"key": 0, "found": 0} for s in SEVERITIES}
    for it in items:
        by[it["severity"]]["key"] += 1
    for it, _ in pairs:
        by[it["severity"]]["found"] += 1
    return {"video": vid, "recall_by_severity": by,
            "recall": round(len(pairs) / len(items), 3) if items else None,
            "missed": [{"id": m["id"], "severity": m["severity"], "what": m["what"]} for m in missed],
            "extra": [{"id": e.get("id"), "what": e.get("label") or e.get("what")} for e in extra]}


if __name__ == "__main__":
    cmd, root = sys.argv[1], Path(sys.argv[2])
    if cmd == "merge":
        for vid, s in merge(root).items():
            print(vid, s)
    elif cmd == "score":
        print(json.dumps(score(root, sys.argv[3], Path(sys.argv[4])), indent=2, ensure_ascii=False))
    else:
        sys.exit(__doc__)
