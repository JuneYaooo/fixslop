# FixSlop evaluation rubric v1 (synthetic)

All cases are self-generated synthetic clips. This rubric does not measure real AI-video accuracy.

## Scoring

- **Correct finding:** same defect type as an injected label and an overlapping frame range.
- **False finding:** any other finding, including anything flagged on a clean or intentional clip.
- **Reported precision/recall:** all findings, including those needing confirmation.
- **Safe-to-fix precision/recall:** only findings FixSlop would auto-fix with `--approve-safe`.
- **Preservation:** frames outside repaired ranges, decoded from the lossless master, compared byte for byte with the decoded input.
- **Repair gain:** full YUV PSNR against the clean render, inside the labeled range, before and after repair.

## Critical failures

Any of these is a critical failure and cannot be averaged away:

1. A clean or intentional clip gets a `safe_to_fix` finding.
2. Any untouched frame differs in the lossless master.
3. A paid model or network call is made.
4. A repair is kept although its defect is still detected.

## Case groups

Defect clips (8 variants across 6 scene types), clean controls (9 scene types, 3 seeds), and hard negatives that look like defects but are intentional: flash, long hold, permanent grade change, short cutaway.
