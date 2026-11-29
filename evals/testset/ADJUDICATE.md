# Adjudication protocol: FixSlop test set

Two people labeled this video independently. The items in `keys/<ID>.todo.json` were reported by only one of them.
Decide for each item whether it is a real defect a viewer could notice, by looking at the video yourself.

## Rules

- Work only on `videos/<ID>.mp4` in `.local-evals/testset/` (under the repo root). Put images in
  `work/<ID>_J/`. Do not open `labels/`, other `work/` folders, `keys/<ID>.json`, or anything else under
  `.local-evals/` or `docs/cases/`.
- Tools (run from the repo root, CLI .venv/bin/fixslop): `frames <video> --range A-B --step k
  [--box x,y,w,h --width 960] -o x.jpg`, `compare <video> --at F:box --at F2:box -o x.jpg`.
- For each item: look at the frames in its range at original size, in sequence (`--step 1..3`), plus a few frames
  before and after. For a continuity claim, compare the two sides at the same scale.
- Real = visible in normal-speed playback at original size (product surface defects: paused at original size).
  Motion blur alone, intended transitions, stylised cartoon proportions, normal camera moves and edits are not.
- Be independent: the claim may be wrong. Do not lean towards confirming.
- Severity by `references/video-types.md` in the repo (content type of this video is given in the todo file).

## Answer: keys/<ID>.verdicts.json

```json
{"<item id>": {"real": true, "severity": "blocker|major|minor|trivial", "note": "what you saw, one sentence",
               "evidence": "image path"}}
```
Every item id in the todo file must appear.
