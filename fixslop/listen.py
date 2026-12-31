"""Optional speech transcription so the agent can 'hear' dialogue.

Engines the user installs themselves (nothing is bundled):
- Qwen3-ASR + Qwen3-ForcedAligner via `mlx-qwen3-asr` (Apache-2.0, Apple silicon): preferred.
  On a 40 s Chinese story it fixed most of Whisper-base's misheard words and ran in 3.7 s.
- OpenAI Whisper (`whisper` package or CLI): fallback.
Transcripts can still mishear words: they locate lines in time; the agent confirms wording
against subtitles and context.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from .media import MediaError, _run, probe

LISTEN_SCHEMA = "fixslop.listen/v1"
_PUNCT = set("，。？！、；：,.?!;:…—~～\"'“”‘’（）()《》【】 ")
_LANG = {"zh": "Chinese", "en": "English", "ja": "Japanese", "ko": "Korean", "yue": "Cantonese"}


def _qwen_cmd() -> list[str] | None:
    import os
    exe = os.environ.get("FIXSLOP_QWEN_ASR") or shutil.which("mlx-qwen3-asr")
    return [exe] if exe and Path(exe).exists() else None


def _qwen_json(wav: Path, language: str | None, tmp: Path, context: str = "") -> dict:
    cmd = _qwen_cmd()
    if not cmd:
        raise MediaError("mlx-qwen3-asr not found")
    args = [*cmd, str(wav), "--timestamps", "--forced-aligner", "Qwen/Qwen3-ForcedAligner-0.6B",
            "-f", "json", "-o", str(tmp), "--no-progress"]
    if language:
        args += ["--language", _LANG.get(language, language)]
    if context:
        args += ["--context", context]
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = tmp / (wav.stem + ".json")
    if proc.returncode != 0 or not out.exists():
        # the useful part is the last error line, not progress noise before it
        lines = [ln for ln in proc.stderr.strip().splitlines() if ln.strip()]
        err = next((ln for ln in reversed(lines) if "Error" in ln or "error" in ln), lines[-1] if lines else "")
        raise MediaError(f"mlx-qwen3-asr failed: {err.strip()[:300]}")
    data = json.loads(out.read_text(encoding="utf-8"))
    return {"language": data.get("language"), "segments": _lines_from_units(data["text"], data.get("segments", []))}


def _join(words: list[str]) -> str:
    """Chinese characters join directly; Latin words need a space between them."""
    out = ""
    for w in words:
        if out and w and out[-1].isascii() and out[-1].isalnum() and w[0].isascii() and w[0].isalnum():
            out += " "
        out += w
    return out


def _lines_from_units(text: str, units: list[dict], gap: float = 0.6) -> list[dict]:
    """Qwen's aligner gives per-character (or per-word) times without punctuation; rebuild
    sentence-like lines from the punctuated text, also breaking on pauses longer than `gap`."""
    lines, words, i, pos = [], [], 0, 0

    def close():
        if words:
            lines.append({"start": words[0]["start"], "end": words[-1]["end"],
                          "text": _join([w["word"] for w in words]), "words": list(words)})
            words.clear()
    while pos < len(text):
        ch = text[pos]
        if ch in _PUNCT:
            if ch not in " ":
                close()
            pos += 1
            continue
        if i >= len(units):
            break
        u = units[i]
        ut = u["text"].strip()
        if words and u["start"] - words[-1]["end"] > gap:
            close()
        words.append({"word": ut, "start": float(u["start"]), "end": float(u["end"])})
        pos += max(1, len(ut)) if text.startswith(ut, pos) else 1
        i += 1
    close()
    return lines


def _whisper_available() -> bool:
    try:
        import whisper  # type: ignore  # noqa: F401
        return True
    except ImportError:
        return bool(shutil.which("whisper"))


def _whisper_json(wav: Path, model: str, language: str | None, tmp: Path) -> dict:
    try:
        import whisper  # type: ignore
    except ImportError:
        whisper = None
    if whisper is not None:
        m = whisper.load_model(model)
        return m.transcribe(str(wav), language=language, word_timestamps=True, verbose=None)
    exe = shutil.which("whisper")
    if not exe:
        raise MediaError("no Whisper found: install it yourself (pip install openai-whisper) "
                         "or skip `listen` and check sound by ear")
    cmd = [exe, str(wav), "--model", model, "--word_timestamps", "True", "--output_format", "json",
           "--output_dir", str(tmp), "--verbose", "False"]
    if language:
        cmd += ["--language", language]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = tmp / (wav.stem + ".json")
    if proc.returncode != 0 or not out.exists():
        raise MediaError(f"whisper failed: {proc.stderr.strip()[-400:]}")
    return json.loads(out.read_text(encoding="utf-8"))


def subtitle_check(lines: list[dict], texts: list[dict], fps: float, slack_s: float = 0.6) -> list[dict]:
    """Compare each spoken line with on-screen text visible around the same time (from `look`).
    Flags lines whose words are not on screen: a typo or wrong subtitle (E9), a missing
    subtitle, or a misheard transcript. The agent decides which."""
    from .look import norm_text
    import difflib
    out = []
    for ln in lines:
        said = norm_text(ln["text"])
        if len(said) < 2:
            continue
        a, b = ln["start_s"] - slack_s, ln["end_s"] + slack_s
        near = sorted((t for t in texts if t["first_s"] <= b and t["last_s"] + 0.5 >= a), key=lambda t: t["first_s"])
        # a spoken line often straddles two captions: also try each caption joined with the next one
        cands = near + [{"text": f"{x['text']} {y['text']}"} for x, y in zip(near, near[1:])]
        best, best_text, best_shown = 0.0, None, ""
        for t in cands:
            shown = norm_text(t["text"])
            if not shown:
                continue
            m = difflib.SequenceMatcher(None, said, shown)
            covered = sum(bl.size for bl in m.get_matching_blocks()) / len(said)
            if covered > best:
                best, best_text, best_shown = covered, t["text"], shown
        if best >= 1.0:
            continue
        if best < 0.3:  # nothing on screen is this line's subtitle (product labels, signs and so on)
            best_text = None
        diff = []
        if best_text is not None:
            blocks = [bl for bl in difflib.SequenceMatcher(None, said, best_shown).get_matching_blocks() if bl.size]
            if blocks:  # crop the screen text to the stretch that lines up with this line
                j0 = max(0, blocks[0].b - blocks[0].a)
                j1 = min(len(best_shown), blocks[-1].b + blocks[-1].size + (len(said) - blocks[-1].a - blocks[-1].size))
                best_shown = best_shown[j0:j1]
            m = difflib.SequenceMatcher(None, said, best_shown)
            # Only the part of the screen text that lines up with this line, not the rest of it.
            diff = [f"{said[i1:i2] or '∅'}→{best_shown[j1:j2] or '∅'}"
                    for op, i1, i2, j1, j2 in m.get_opcodes() if op != "equal" and i1 < len(said) and (i2 > i1 or 0 < i1)]
            diff = [d for d in diff if not d.startswith("∅→")] or diff[:1]
        what = ("no subtitle on screen for this line" if best_text is None
                else "spoken line and on-screen text differ" if best < 0.75
                else "small difference: a subtitle typo, or homophones the transcript cannot tell apart (他/她, 的/得)")
        out.append({"type": "E9", "start_s": ln["start_s"], "end_s": ln["end_s"],
                    "start_frame": ln["start_frame"], "end_frame": ln["end_frame"], "said": ln["text"],
                    "on_screen": best_text, "match": round(best, 2), "diff": diff, "what": what})
    return out


def listen(input_path: str | Path, out_dir: str | Path, model: str = "base", language: str | None = None,
           scan_json: str | Path | None = None, engine: str = "auto", context: str = "",
           look_json: str | Path | None = None) -> dict:
    src = Path(input_path)
    info = probe(src)
    if not info.has_audio:
        raise MediaError("no audio track")
    fps = float(info.fps)
    scan = json.loads(Path(scan_json).read_text(encoding="utf-8")) if scan_json else {}
    shots = scan.get("shots", [])
    n = len(info.frame_times) - 1 if info.frame_times else scan.get("input", {}).get("frames")
    if info.frame_times:
        for shot in shots:  # old scans may have been labelled with the nominal frame rate
            shot["start_s"] = info.seconds_at(shot["start_frame"])
            shot["end_s"] = info.seconds_at(shot["end_frame"] + 1)

    def shot_of(t: float) -> str | None:
        for s in shots:
            if s["start_s"] <= t < s["end_s"]:
                return s["id"]
        return shots[-1]["id"] if shots and t >= shots[-1]["start_s"] else None

    with tempfile.TemporaryDirectory(prefix="fixslop-listen-") as tmp:
        wav = Path(tmp) / "speech.wav"
        _run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-map", "0:a:0", "-ac", "1", "-ar", "16000", str(wav)])
        auto_engine = engine == "auto"
        if auto_engine:
            engine = "qwen" if _qwen_cmd() else "whisper"
        fallback = None
        if engine not in ("qwen", "whisper"):
            raise ValueError("engine must be auto, qwen or whisper")
        if engine == "qwen":
            try:
                raw = _qwen_json(wav, language, Path(tmp), context)
                model = "Qwen3-ASR-0.6B + Qwen3-ForcedAligner-0.6B"
            except MediaError as exc:
                if not (auto_engine and _whisper_available()):
                    raise
                fallback = f"{exc}; fell back to Whisper ({model})"
                engine = "whisper"
        if engine == "whisper":
            raw = _whisper_json(wav, model, language, Path(tmp))
    segments = []
    for seg in raw.get("segments", []):
        a, b = float(seg["start"]), float(seg["end"])
        first, last = info.frame_at(a), info.last_before(b)
        if n:
            first, last = min(first, n - 1), min(last, n - 1)
        item = {"start_s": round(a, 2), "end_s": round(b, 2),
                "start_frame": first, "end_frame": max(first, last),
                "text": seg["text"].strip()}
        if shots:
            item["shots"] = [sh["id"] for sh in shots if sh["start_s"] < b and sh["end_s"] > a] or \
                [x for x in (shot_of(a),) if x]
        words = [{"w": w["word"].strip(), "start_s": round(float(w["start"]), 2), "end_s": round(float(w["end"]), 2)}
                 for w in seg.get("words", [])]
        if words:
            item["words"] = words
        segments.append(item)
    report = {"schema": LISTEN_SCHEMA, "input": str(src), "model": model, "language": raw.get("language", language),
              **({"engine_note": fallback} if fallback else {}),
              **({"speech": "no speech detected: sound effects or music only, so nothing to compare with subtitles"}
                 if not segments else {}),
              "segments": segments,
              "note": "machine transcript: words can be misheard; use it to find lines in time, "
                      "and confirm wording against subtitles before calling anything a dialogue error"}
    look = json.loads(Path(look_json).read_text(encoding="utf-8")) if look_json else None
    if look and look.get("failed_frames"):
        report["subtitles"] = "comparison skipped because visual detection was incomplete"
    elif look is not None:
        checks = subtitle_check(segments, look["text"], fps)
        missing = [c for c in checks if c["on_screen"] is None]
        spoken = [s for s in segments if len(s["text"]) >= 2]
        if spoken and len(missing) >= 0.8 * len(spoken):
            # no subtitles at all is a property of the video, not one problem per line
            checks = [c for c in checks if c["on_screen"] is not None]
            report["subtitles"] = (f"no on-screen subtitles for {len(missing)} of {len(spoken)} spoken lines: "
                                   "the video has no subtitles (fine for narration-only ads; P-class note if the "
                                   "platform expects them)")
        report["subtitle_check"] = checks
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "transcript.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report
