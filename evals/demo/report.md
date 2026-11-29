# FixSlop diagnosis: input.mp4

5 finding(s), 4 safe to fix, 1 need confirmation. Estimated credits: 0.

| ID | Defect | Time (s) | Frames | Confidence | Status | Proposed repair | Level | Credits |
|---|---|---|---|---|---|---|---|---|
| F001 | audio_offset | 0.000-5.000 | 0-120 | 0.70 | needs_confirmation | audio_shift | 1 | 0 |
| F002 | glitch_frames | 0.750-0.792 | 18-19 | 1.00 | safe_to_fix | interpolate | 1 | 0 |
| F003 | flicker | 1.333-2.167 | 32-52 | 1.00 | safe_to_fix | deflicker | 1 | 0 |
| F004 | color_jump | 3.000-3.833 | 72-92 | 0.94 | safe_to_fix | color_match | 1 | 0 |
| F005 | dropped_frames | 4.333-4.417 | 104-106 | 0.88 | safe_to_fix | interpolate | 1 | 0 |

Detectors cover flicker, flashes, color jumps, glitch frames, repeated frames and constant A/V offset. They do not check faces, hands, physics or text.
