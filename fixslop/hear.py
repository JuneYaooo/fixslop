"""Watch and listen with a model that takes video with its sound (Gemini-class), for what an agent reading
still frames cannot check: lip sync, voice, mispronounced or cut-off words, pops, dropouts, missing or misplaced
sound effects, emotion that does not match the picture, and motion that only shows in playback.

The model is the user's own: Gemini's API with GEMINI_API_KEY, or any OpenAI-compatible endpoint the user
configures (FIXSLOP_AV_BASE_URL, FIXSLOP_AV_API_KEY, FIXSLOP_AV_MODEL). fixslop names and bundles no gateway.

Nothing leaves the machine unless `yes=True`: without it the call makes the small proxy clip (long side 720 px,
mono audio), estimates the input tokens and writes the request it would send. Answers are leads, not verdicts: every
one is mapped to frames and still goes through the four-part gate (see references/video-types.md).
"""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from .media import MediaError, _run, probe
from .timeline import count_frames

HEAR_SCHEMA = "fixslop.hear/v1"
GEMINI_API = "https://generativelanguage.googleapis.com"
INLINE_MAX = 14 * 1024 * 1024        # Gemini inline limit is 20 MB after base64
# Gemini's documented video cost: about 258 tokens a frame (66 at low media resolution) plus 32 a second of audio
TOKENS_PER_FRAME = {"default": 258, "low": 66}
AUDIO_TOKENS_PER_S = 32

PROMPT = """You are checking an AI-generated video for defects a viewer would notice while watching WITH SOUND.
Video type: {video_type}. Duration {duration:.1f}s. Shot cuts at seconds: {cuts}.
{transcript}
Check, with timestamps in seconds:
- S2 lip sync: when someone speaks or sings, does the mouth match the words; does the right person's mouth move.
- S3 dialogue cut off or missing; S4 mispronounced, garbled or swallowed words; S5 robotic voice; S6 voice emotion
  that does not match the face or scene; S7 the same character's voice changing between shots.
- S8 sound effects missing or out of place for visible events (door, footsteps, impact, pouring); S9 pops, clicks,
  sudden level jumps at cuts; S11 background sound cutting out within a scene; music cut off abruptly.
- Picture problems that only show in motion (things morphing, appearing, vanishing, limbs bending wrongly): report
  them too as check_id "M".
Only report what you actually perceive. No speech means no lip sync check. Ignore intentional cuts and transitions.
Answer JSON only:
{{"speech": true/false, "music": true/false,
  "findings": [{{"start_s": 0.0, "end_s": 0.0, "check_id": "S2", "what": "one sentence",
                "perceived": "heard|seen|both", "confidence": "sure|likely|maybe"}}],
  "clean": ["what you checked and found fine"]}}"""


def backend() -> str | None:
    if os.getenv("FIXSLOP_AV_BASE_URL", "").strip():
        return "openai"
    if os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip():
        return "gemini"
    return None


def clip_fps(duration: float) -> float:
    """Frames a second the model samples: dense enough for lip sync on short videos, Gemini's default on long ones."""
    return 4.0 if duration <= 60 else 2.0 if duration <= 180 else 1.0


def estimate_tokens(duration: float, fps: float, resolution: str = "low") -> int:
    return int(duration * (fps * TOKENS_PER_FRAME[resolution] + AUDIO_TOKENS_PER_S)) + 1200


def _proxy(src: Path, dest: Path) -> Path:
    info = probe(src)
    scale = "scale='if(gt(iw,ih),min(720,iw),-2)':'if(gt(iw,ih),-2,min(720,ih))'"
    args = ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vf", scale, "-c:v", "libx264", "-crf", "28",
            "-preset", "veryfast", "-pix_fmt", "yuv420p"]
    args += ["-c:a", "aac", "-ac", "1", "-b:a", "64k"] if info.has_audio else ["-an"]
    _run(args + ["-movflags", "+faststart", str(dest)])
    return dest


def _post(url: str, body: dict, headers: dict, timeout: float = 600.0) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "fixslop", **headers})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as exc:
            msg = exc.read()[:300].decode("utf-8", "replace")
            if exc.code < 500 or attempt == 2 or "model_not_found" in msg:
                raise MediaError(f"model request failed: HTTP {exc.code}: {msg}") from None
        except urllib.error.URLError as exc:
            if attempt == 2:
                raise MediaError(f"model request failed: {exc.reason}") from None
        time.sleep(10 * (attempt + 1))
    raise MediaError("model request failed")


def _parse(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b < 0:
        raise MediaError(f"model answer is not JSON: {text[:200]!r}")
    return json.loads(text[a:b + 1])


def _ask_gemini(clip: Path, prompt: str, fps: float, resolution: str, model: str) -> dict:
    key = os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()
    if clip.stat().st_size > INLINE_MAX:
        raise MediaError("the proxy clip is over 14 MB; check a shorter range with --range")
    part = {"inline_data": {"mime_type": "video/mp4", "data": base64.b64encode(clip.read_bytes()).decode()},
            "video_metadata": {"fps": fps}}
    body = {"contents": [{"role": "user", "parts": [part, {"text": prompt}]}],
            "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json",
                                 "mediaResolution": "MEDIA_RESOLUTION_LOW" if resolution == "low" else
                                 "MEDIA_RESOLUTION_MEDIUM"}}
    data = _post(f"{GEMINI_API}/v1beta/models/{model}:generateContent", body, {"x-goog-api-key": key})
    try:
        text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
    except (KeyError, IndexError, TypeError) as exc:
        raise MediaError(f"no answer: {str(data)[:200]}") from exc
    return {"answer": _parse(text), "usage": data.get("usageMetadata", {})}


def _ask_openai(clip: Path, prompt: str, model: str) -> dict:
    base = os.getenv("FIXSLOP_AV_BASE_URL", "").strip().rstrip("/")
    key = os.getenv("FIXSLOP_AV_API_KEY", "").strip()
    url = "data:video/mp4;base64," + base64.b64encode(clip.read_bytes()).decode()
    kind = os.getenv("FIXSLOP_AV_VIDEO_PART", "video_url").strip()   # how this endpoint takes a video
    part = {"type": kind, kind: {"url": url}} if kind in ("video_url", "image_url") else \
           {"type": "file", "file": {"file_data": url, "filename": "clip.mp4"}}
    body = {"model": model, "temperature": 0.2,
            "messages": [{"role": "user", "content": [part, {"type": "text", "text": prompt}]}]}
    data = _post(f"{base}/chat/completions", body, {"Authorization": f"Bearer {key}"} if key else {})
    try:
        text = data["choices"][0]["message"]["content"]
        if isinstance(text, list):
            text = "".join(p.get("text", "") for p in text)
    except (KeyError, IndexError, TypeError) as exc:
        raise MediaError(f"no answer: {str(data)[:200]}") from exc
    return {"answer": _parse(text), "usage": data.get("usage", {})}


def hear(input_path: str | Path, out_dir: str | Path, scan_json: str | Path | None = None,
         transcript_json: str | Path | None = None, video_type: str = "unknown", yes: bool = False,
         fps: float | None = None, resolution: str = "low", model: str | None = None,
         start_s: float | None = None, end_s: float | None = None) -> dict:
    src = Path(input_path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    info = probe(src)
    n = count_frames(src)
    full = info.seconds_at(n)
    if start_s is not None or end_s is not None:
        a, b = max(0.0, start_s or 0.0), min(full, end_s or full)
        clip_src = out / "hear_range.mp4"
        _run(["ffmpeg", "-v", "error", "-y", "-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-i", str(src),
              "-c:v", "libx264", "-crf", "18", "-c:a", "aac", str(clip_src)])
    else:
        a, b, clip_src = 0.0, full, src
    clip = _proxy(clip_src, out / "hear_clip.mp4")
    duration = b - a
    fps = fps or clip_fps(duration)
    cuts = []
    if scan_json:
        shots = json.loads(Path(scan_json).read_text(encoding="utf-8"))["shots"]
        times = (info.seconds_at(s["start_frame"]) if info.frame_times else s["start_s"] for s in shots[1:])
        cuts = [round(t - a, 2) for t in times if a < t < b]
    lines = []
    if transcript_json:
        for seg in json.loads(Path(transcript_json).read_text(encoding="utf-8")).get("segments", []):
            if a <= seg["start_s"] < b:
                lines.append(f"  {seg['start_s'] - a:.2f}-{seg['end_s'] - a:.2f}s: {seg['text']}")
    transcript = ("Machine transcript (words can be misheard):\n" + "\n".join(lines)) if lines else \
        "No transcript given; decide yourself whether there is speech."
    prompt = PROMPT.format(video_type=video_type, duration=duration, cuts=", ".join(map(str, cuts)) or "none",
                           transcript=transcript)
    which = backend()
    model = model or os.getenv("FIXSLOP_AV_MODEL", "").strip() or ("gemini-3.7-flash" if which == "gemini" else "")
    est = estimate_tokens(duration, fps, resolution)
    report = {"schema": HEAR_SCHEMA, "input": str(src), "range_s": [round(a, 3), round(b, 3)], "backend": which,
              "model": model, "fps": fps, "media_resolution": resolution, "estimated_input_tokens": est,
              "clip": str(clip), "clip_mb": round(clip.stat().st_size / 1e6, 2)}
    (out / "hear_prompt.txt").write_text(prompt, encoding="utf-8")
    if not yes or not which:
        report["dry_run"] = True
        (out / "hear.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        return report
    if which == "openai" and not model:
        raise MediaError("set FIXSLOP_AV_MODEL to a model of your endpoint that takes video with sound")
    got = _ask_gemini(clip, prompt, fps, resolution, model) if which == "gemini" else _ask_openai(clip, prompt, model)
    ans = got["answer"]
    for f in ans.get("findings", []):
        s0, s1 = a + float(f.get("start_s", 0)), a + float(f.get("end_s", f.get("start_s", 0)))
        f["seconds"] = [round(s0, 2), round(s1, 2)]
        f["frames"] = [min(n - 1, info.frame_at(t)) for t in (s0, s1)]
        f["source"] = "hear"
    report.update({"speech": ans.get("speech"), "music": ans.get("music"), "findings": ans.get("findings", []),
                   "clean": ans.get("clean", []), "usage": got["usage"]})
    (out / "hear.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report
