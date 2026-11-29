# Labeling protocol: FixSlop test set

You are building the answer key for one AI-generated video. Be exhaustive: the goal is to list **every defect a
viewer could notice**, so later we can measure how much the fast checking flow misses. Take your time; tokens are
not the constraint here, completeness is.

## Rules

- Work only on your video `videos/<ID>.mp4` (in `.local-evals/testset/` under the repo root).
- Write all your outputs under `work/<ID>_<PASS>/`. Write your answer to `labels/<ID>_<PASS>.json`.
- **Do not read** anything else under `.local-evals/` (other labels, other work folders, older runs), nor
  `docs/cases/`. They may contain answers and would make this key worthless.
- You may read `SKILL.md` and `references/` in the repo for the problem taxonomy (IDs like V1, X17, K1) and the
  severity rules (`references/video-types.md`).
- Do not spend money: never run `fixslop regen`.

## Tools (run from the repo root, CLI: .venv/bin/fixslop)

```
fixslop scan  <video> -o work/<ID>_<PASS>
fixslop diagnose <video> -o work/<ID>_<PASS>/tech --scan work/<ID>_<PASS>/scan.json
fixslop look  <video> -o work/<ID>_<PASS>/look --scan work/<ID>_<PASS>/scan.json
fixslop listen <video> -o work/<ID>_<PASS> --scan work/<ID>_<PASS>/scan.json --look work/<ID>_<PASS>/look/look.json   # if there is speech
fixslop frames <video> --range A-B --step k [--box x,y,w,h --width 960] -o x.jpg
fixslop compare <video> --at F:x,y,w,h --at F2:x,y,w,h -o x.jpg
```

## How to look (all of it)

1. Every `detail/` frame at full size, every `shots/` sheet, every `cuts_*` sheet, timeline, `audio.png`.
2. Every tile of the `look` galleries (hands, faces, face_refs).
3. Every shot with motion: `frames --step 3` through the whole shot (not only the sampled frames). Hands, faces,
   limbs, clothing fasteners, products, liquids, text.
4. Continuity across cuts and across shots of the same character / product / scene (`compare` same-scale crops).
5. Speech and subtitles if any (`listen`); you cannot hear, so only check what the transcript and pictures show.
6. Technical: `diagnose` report, scan warnings — confirm each by looking.

Judge at normal viewing: a defect counts if you can see it in normal-speed playback of consecutive frames at
original size (product surface defects: paused at original size counts). Motion blur alone is not a defect.
Stylised proportions in cartoons are not defects; broken structure in them is.

## Answer: labels/<ID>_<PASS>.json

```json
{
  "video": "T0X",
  "labeler": "<PASS>",
  "content_type": "ecommerce | drama | talking | animal | ambient | dance | mv | explainer | other",
  "style": "realistic | 3d_cartoon | 2d_cartoon | other",
  "made_by": ["motion_transfer", "lip_sync", "image_to_video", "species_swap", "outfit_swap", "text_to_video", "unknown"],
  "findings": [
    {"id": "<PASS>01", "frames": [A, B], "seconds": [a, b], "box": [x, y, w, h] or null,
     "check_id": "V1", "k": "K1", "severity": "blocker|major|minor|trivial",
     "visibility": "obvious|paused|zoomed", "confidence": "sure|likely|maybe",
     "what": "one sentence", "evidence": "path of the image that shows it"}
  ],
  "clean": ["what you checked and found fine, one line each"],
  "not_checked": ["what you could not check and why"],
  "minutes": 0, "images_opened": 0
}
```

Frame ranges: first and last frame where the defect is visible (scan.json frame numbers). One finding per distinct
defect; the same defect recurring in several shots may be one finding per shot.
