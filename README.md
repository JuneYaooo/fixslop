<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/brand/logo-light.svg">
  <img src="docs/brand/logo-dark.svg" width="340" alt="fixslop">
</picture>

**Rescue flawed AI video takes — stop re-rolling, pinpoint the frame, and patch what broke.**

Free local fixes when they work; otherwise a masked AI repaint of just the broken seconds, 3–4 s per attempt. In the three cases below, that came to 14%–64% of one full re-roll.<br>
Captions, subtitles, music, and every other frame stay byte-identical, verified by blind review.

English | [简体中文](README.zh-CN.md)

[![Stars](https://img.shields.io/github/stars/JuneYaooo/fixslop?style=flat)](https://github.com/JuneYaooo/fixslop/stargazers)
![Python](https://img.shields.io/badge/python-%E2%89%A53.10-blue)
![Agent](https://img.shields.io/badge/runs%20in-Claude%20Code%20%7C%20Codex-8A2BE2)
![Local](https://img.shields.io/badge/scan%20%26%20L0--L2-local%20%C2%B7%20free-16825D)
[![License: CC BY-NC-ND 4.0](https://img.shields.io/badge/license-CC%20BY--NC--ND%204.0-DC2626)](LICENSE)

⭐ *If FixSlop saves you a re-roll, star this repo so more creators can find it!*

<a href="docs/cases/puffer.md">
  <img src="docs/cases/puffer/full_en.gif" width="480" alt="Side-by-side in sync: on the left, a zipped puffer jacket splits open on its own without anyone touching the zipper; on the right, FixSlop keeps the zipper closed throughout">
</a>

<sub>Left: original AI try-on clip where a zipped puffer jacket splits open on its own. Right: repaired by FixSlop — zipper stays closed throughout, while 361 kept frames and outside-mask pixels stay byte-identical (11 s repainted for two fixes, including one retry).</sub>

</div>

## A full checkup for your video

From hands and faces to captions and sound, it checks one kind of flaw at a time. These are the slips AI video makes most often:

- **Leftover humans in animal remakes.** Cats or dogs standing in for people, yet the groom still has human hands with knuckles and nails, a real face peeks out behind the bride, or a passer-by in the background is plainly a person.
- **Hands.** Extra or fused fingers, a V-sign whose fingers melt into a lump, a hand that turns into a paw halfway through a shot.
- **Physics that makes no sense.** Things open or close with nobody touching them, a hand passes through a body, props appear and vanish, water flows the wrong way.
- **Different person after a seam.** Where two generated clips are joined, the face, hair or props quietly change.
- **Garbled text.** Logos, signs and labels that turn into gibberish or change from shot to shot.
- **Captions and sound.** A subtitle that bleeds into the next shot, lines that don't match what is said, a pop at a cut, plus flicker, stray frames and judder.

## Quick start

FixSlop is built for AI coding agents. Open Claude Code, Codex, or any agent that can run commands, and send:

```text
Install https://github.com/JuneYaooo/fixslop, then check this AI video for broken shots and continuity errors: /path/to/video.mp4
Show me the check report and what each fix costs, and change nothing until I approve.
```

No CLI flags to memorize — the whole workflow takes three steps:

1. **Get a read-only checkup (free)**: The agent sets up the environment, scans the video shot by shot, and opens a local interactive report `report.html` (plus `report.md`) showing exact frame ranges, zoomed-in evidence, and a ranked repair menu that shows whether each fix is free or a paid repaint, and how many seconds it repaints.
2. **Pick from the menu**: Reply in plain language (for example, `Use the recommended fix for P001, leave P002 as-is`). Until you choose, your video is untouched and nothing is charged.
3. **Receive a verified master**: The agent splices the patch, restores protected captions and audio, runs **byte-level frame verification** plus an **unlabelled blind review** by a fresh agent (auto-rolling back if the repair isn't clearly better), and delivers the repaired video with `acceptance.html`.

> Requires `ffmpeg` and Python 3.10+ on your machine. Reports and replies follow whichever language you ask in (English or Chinese).

## Real-world repairs

Every clip below is a real AI-generated video diagnosed, patched, and verified end-to-end by an agent running FixSlop:

<table>
<tr><td>
<b>1. E-commerce product clip · Clump of fluff inside a vest</b> · 17 s · 2 shots · <b>4 s repainted, ~23% of a full re-roll</b><br>
A grey-white clump of fluff sits inside the black vest front for 4 full seconds. FixSlop repainted only the torso strip and composited just the masked patch around the flaw — 397/397 kept frames stay byte-identical, length and music are untouched, and blind review passed on the first try.<br><br>
<div align="center"><a href="docs/cases/vest.md"><img src="docs/cases/vest/full_en.gif" width="580" alt="Before and after removing foreign fluff on the vest"></a></div>
<a href="docs/cases/vest/original.mp4">Original video</a> · <a href="docs/cases/vest/fixed.mp4">Repaired video</a> · <a href="docs/cases/vest/report/report.md">Check report</a> · <a href="docs/cases/vest/report/acceptance.md">Acceptance report</a> · <a href="docs/cases/vest.md">Case write-up (ZH)</a>
</td></tr>
<tr><td>
<b>2. 4K cat wedding · Human leftovers in an all-cat scene</b> · 64 s · 51 shots · <b>three 3 s repaints, ~14% of a full re-roll</b><br>
Everyone at a 4K wedding was turned into a cat — except one human guest in the background and the groom's human hands with fingernails across three shots. The guest was reframed out for free; the hands were repainted into tabby paws via tracked masks while captions, frame count, and music stayed untouched.<br><br>
<div align="center"><img src="docs/cases/cats/paws_en.gif" width="580" alt="Four zoomed-in repairs on the 4K cat wedding"></div>
<a href="docs/cases/cats/report/report.md">Check report (ZH)</a> · <a href="docs/cases/cats/report/acceptance.md">Acceptance report (ZH)</a> <sub>(GIF slowed 2× to show detail)</sub>
</td></tr>
<tr><td>
<b>3. E-commerce try-on · Zipped puffer splits open on its own + mutated V-sign hands</b> · 17 s · 2 shots · <b>11 s repainted for two fixes (one retry), ~64% of a full re-roll</b><br>
During motion transfer, a fully zipped puffer jacket rips open from the belly without anyone touching the zipper (left), and shot 2 freezes on V-sign hands with an extra mutated finger growing from the palm (right). Masked AI repaint with SAM 2.1 fixed both spots — 361/361 kept frames and 155/155 masked frames outside the mask are byte-identical, passing both blind reviews.<br><br>
<p align="center">
  <a href="docs/cases/puffer.md"><img src="docs/cases/puffer/p001.jpg" width="49%" alt="P001 spontaneous zipper split zoom triptych"></a>
  <a href="docs/cases/puffer.md"><img src="docs/cases/puffer/p002.jpg" width="49%" alt="P002 mutated V-sign hands zoom triptych"></a>
</p>
<a href="docs/cases/puffer/original.mp4">Original video</a> · <a href="docs/cases/puffer/fixed.mp4">Repaired video</a> · <a href="docs/cases/puffer/report/report.md">Check report</a> · <a href="docs/cases/puffer/report/acceptance.md">Acceptance report</a> · <a href="docs/cases/puffer.md">Case write-up (ZH)</a>
</td></tr>
</table>

## How it works

**Clean division of labor:** the agent handles looking, listening, comparing character/product reference sheets, and choosing strategies; `fixslop` commands handle everything that must be exact — frame indices, lossless splicing, caption restoration, and byte-level verification.

**Local texture repair** · [`fixslop patch`](references/repairs.md#从原片取样修补clone) copies clean pixels from the same video onto a moving area. Mark the defect on keyframes and let FixSlop find a nearby texture, or specify the source yourself. Inspect the source and masks before rendering. No generation model is required. For a bending surface, [`fixslop warp`](references/repairs.md#随形修补warp) fits source pixels to manually marked control points, restores foreground occlusions and highlights transitions for review. With either method, [`fixslop follow`](references/repairs.md#稀疏关键帧跟踪follow) tracks motion between marked keyframes and flags frames to inspect before rendering. For a drifting patch it rechecks adjacent frames in both directions and stops if neither path is reliable.

![FixSlop workflow](docs/flow/fixslop-flow_en.svg)

1. **Read-only scan**: Cuts shots and extracts overview sheets, 1-fps shot strips plus motion-peak frames, zoomed hand & face galleries, OCR text tracks, and audio beat/loudness curves.
2. **4-gate filter**: Ranks findings by video type and requires every candidate to pass four gates — visible at normal 1× playback, precondition holds, not an intentional edit, and independently spotted blind by a fresh agent — so motion blur or harmless cuts never trigger bad edits.
3. **Best-result-first menu & surgical patch**: Recommends the option that looks best (free when a local fix genuinely solves it cleanly, otherwise a masked repaint, stating how many seconds it repaints). Once approved, only the broken frames or masked pixels change while protected captions and audio are restored.
4. **Byte proof + blind review**: `verify` checks kept-frame hashes, protected caption boxes, and audio samples; `blind` shuffles original and repaired clips without labels for a fresh agent and automatically rolls back anything that isn't clearly better.

## What it checks & how it repairs

### 7 problem categories

| Category | Typical AI video flaws | What the tools prepare | What the agent judges |
|---|---|---|---|
| `T` Technical | Glitch frames, flicker, color jumps, dropped/frozen frames, pulldown judder | Signal-level detection; some auto-repairable | Visually confirms and rules out intentional flash transitions |
| `V` Visual breakage | Extra/fused fingers, broken faces, clipping, bad physics, garbled sign text | Zoomed hand & face galleries, on-screen OCR | Inspects every crop tile and HD frame |
| `M` In-shot drift | Zipped clothes splitting open unprompted, morphing props, face twitching, moonwalk | Motion-peak frames & hand–torso interaction windows | Checks consecutive frames for state conservation |
| `X` Cross-shot continuity | Outfit/face swaps across cuts, product drift at generation seams, human leftovers | Flags missed-cut seams & per-shot face strips | Builds reference sheets and runs same-scale side-by-side comparisons |
| `S` Sound & lip sync | Speech/subtitle mismatches, audio dropouts, cut pops, loudness jumps | Speech transcription, line-by-line diff, LUFS curve | Reviews text diffs; flags lip sync, timbre & emotion for your ears |
| `E` Editing & packaging | Captions bleeding across cuts, replayed actions, stray frames, jarring jump cuts | Cut-boundary strips & caption-bleed candidates | Evaluates against pacing and music beats |
| `R` Reference mismatch | Wrong product color/material, garbled brand label, surface stains, missing script props | Zoomed product sampling across shots | Compares directly against your product photos or script |

### Repair levels (ranked by visual quality, free whenever clean)

| Level | Where it runs | Cost | Techniques | Best suited for |
|---|---|---|---|---|
| `L0` | Local (offline) | **Free** | Cut bad span, hold clean neighbor frame, swap clean footage from same shot | 1-frame glitches, 1–2 frame caption bleed across cuts, replayed actions |
| `L1` | Local (offline) | **Free** | RIFE / FFmpeg slow-motion fill, short morph bridge | Skipping brief hand or continuity slips without changing clip duration or beat sync |
| `L2` | Local (offline) | **Free** | Reframe/crop, color match, SAM-tracked mask recolor, loudness leveling | Pushing edge flaws out of frame; fixing a drifted prop or garment color in isolation |
| `L4` | Your own generation tool or API | **Pay only for the broken seconds** | Masked AI repaint (uploads only a cropped few-second clip, composites mask locally) | Broken hands on the main subject, unprompted garment splits, surface flaws on products |
| `L5` | Your own generation tool or API | **Quoted first** | Reference-guided repair, first/last-frame shot regeneration | Severe cross-shot identity drift or full-shot collapse (runs only after approval) |

**Fixes that need a generated image or video (L4, L5) use your own tools and API.** FixSlop bundles, provides and recommends no generation service: it cuts the broken seconds and writes the prompt, you generate in your own tool and import the result, or write a small adapter so it calls your API, always showing your service's quote and waiting for your OK first.

Full menu filtering rules and 15 FFmpeg / repaint recipes: [references/repairs.md](references/repairs.md).

## Star History

[![Star History Chart](https://api.star-history.com/svg?repos=JuneYaooo/fixslop&type=Date)](https://star-history.com/#JuneYaooo/fixslop&Date)

## FAQ

<details>
<summary><b>Why not just re-roll the whole clip, or trim it in a video editor?</b></summary>

When a 15-second AI clip breaks for 1 second, re-rolling burns credits and time — and the new take often fixes the hand while breaking the face. Manual NLE edits mean scrubbing frame by frame and easily knocking burned-in captions, subtitles, or beat-synced music out of alignment. FixSlop is built for takes that are 90% right: patch the exact frames that broke, automatically preserve captions and audio, and mathematically prove every untouched frame stayed identical.

</details>

<details>
<summary><b>Do I need a paid online video model? How do I hook up my own?</b></summary>

Not unless you pick an `L4`/`L5` fix. Scanning and all `L0–L2` repairs run 100% offline on your machine for free, with no API key. You only need a video edit tool or API when a flaw sits right on the main subject and free framing/timing fixes aren't enough. `fixslop regen` cuts the short clip and writes `job.json` — you can run it in your own tool and bring the result back with `--import`, or provide a small adapter script so FixSlop quotes first and calls it only after your approval (protocol in [references/repairs.md](references/repairs.md)). FixSlop bundles and endorses no paid provider.

</details>

<details>
<summary><b>What optional local tools can I install?</b></summary>

All optional local tools run offline on your machine (your video never leaves disk):

| Tool | What it adds |
|---|---|
| macOS Vision (built-in) | Zero-download text, hand, and face detection on macOS |
| `fixslop[look]` (RapidOCR + YuNet + MediaPipe) | The same text, hand, and face detection on Linux & Windows (downloads ~16 MB of open models on first run) |
| `mlx-qwen3-asr[aligner]` (Apple silicon) | Fast, accurate Chinese & Japanese speech transcription (~4 s per 40 s clip) for subtitle diffing |
| `openai-whisper` | Fallback speech transcription |
| `rife-ncnn-vulkan` | Cleaner slow-motion frame interpolation (0.9–3.2 dB closer to ground truth than FFmpeg in tests) |
| `SAM 2.1` (`transformers`) | Track a hand or garment into a tight pixel mask so everything outside the mask stays untouched |

</details>

<details>
<summary><b>What are the current limitations?</b></summary>

- **Lip sync, voice timbre, and emotion still need human ears**: automated detectors aren't reliable enough yet, so speech segments are flagged for you to listen to.
- **Face moderation on external APIs**: many online video editors reject realistic human faces (cropping below the chin works for hand/torso fixes); generated motion can occasionally drift, which tight masks and blind review catch.
- **Tiny or occluded edge hands/faces**: hands or faces occupying only a few percent of the frame can still be missed visually (2 of 8 missed in one real stress test).
- **OCR language coverage**: macOS Vision reads Chinese, English, Japanese, and Korean; the open `fixslop[look]` backend on Linux/Windows currently reads Chinese and English only.
- **A clean report does not guarantee zero flaws**: automated checks surface candidates; always give important deliverables a final watch.

</details>

## Docs

- [SKILL.md](SKILL.md): end-to-end agent workflow from scan and repair menu to verified delivery
- [references/video-types.md](references/video-types.md): 3D video classification, 9 problem classes (K1–K9), and the 4-gate rules
- [references/checklist.md](references/checklist.md): full 7-category AI video defect checklist
- [references/repairs.md](references/repairs.md): L0–L5 repair toolbox, 15 FFmpeg recipes, and the repaint adapter protocol
- [references/protect-verify.md](references/protect-verify.md): protecting captions, platform AI labels, and audio, plus byte-level verification
- [docs/cases/puffer.md](docs/cases/puffer.md) · [docs/cases/vest.md](docs/cases/vest.md): full end-to-end case write-ups (ZH)

## Community & license

Share feedback, tricky AI video flaws, and repair ideas on [LINUX DO](https://linux.do) or open an [Issue](https://github.com/JuneYaooo/fixslop/issues).

Please only use FixSlop on videos you have the right to edit, and keep platform-required AI-content disclosures intact. Licensed under **[CC BY-NC-ND 4.0](LICENSE)** — personal, non-commercial use only; commercial use and derivatives are prohibited.
