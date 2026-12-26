"""Track one object through a folder of frames with SAM 2.1 and write one mask PNG per frame.

Runs in the user's own Python environment (torch, torchvision, transformers >= 4.56), not in
fixslop's. fixslop calls it as a program:

    python sam_track.py FRAMES_DIR OUT_DIR SEED_INDEX PROMPT_JSON [MODEL] [DEVICE]

PROMPT_JSON: {"box": [x1, y1, x2, y2] or null, "points": [[x, y], ...]} in pixels of the frames.
Tracks forward from the seed frame to the last frame, and backward to the first.
SAM 2.1 code and weights: Apache-2.0 (facebook/sam2.1-hiera-*).
"""

import json
import sys
import time
from pathlib import Path

import numpy as np
import torch
from PIL import Image
from transformers import Sam2VideoModel, Sam2VideoProcessor


def track(model, proc, frames, prompt, device):
    sess = proc.init_video_session(video=frames, inference_device=device, dtype=torch.float32)
    kw = {}
    if prompt.get("box"):
        kw["input_boxes"] = [[prompt["box"]]]
    if prompt.get("points"):
        kw["input_points"] = [[[list(p) for p in prompt["points"]]]]
        kw["input_labels"] = [[[1] * len(prompt["points"])]]
    proc.add_inputs_to_inference_session(inference_session=sess, frame_idx=0, obj_ids=1, **kw)
    model(inference_session=sess, frame_idx=0)
    out = {}
    for o in model.propagate_in_video_iterator(sess):
        m = proc.post_process_masks([o.pred_masks], original_sizes=[[sess.video_height, sess.video_width]],
                                    binarize=True)[0]
        out[o.frame_idx] = m[0, 0].cpu().numpy()
    return out


def main():
    frames_dir, out_dir, seed, prompt_json = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    model_id = sys.argv[5] if len(sys.argv) > 5 else "facebook/sam2.1-hiera-tiny"
    device = sys.argv[6] if len(sys.argv) > 6 else "auto"
    if device == "auto":
        device = "mps" if torch.backends.mps.is_available() else "cuda" if torch.cuda.is_available() else "cpu"
    prompt = json.loads(Path(prompt_json).read_text())
    paths = sorted(frames_dir.glob("[!.]*.png"))
    frames = [Image.open(p).convert("RGB") for p in paths]
    t0 = time.time()
    model = Sam2VideoModel.from_pretrained(model_id).to(device)
    proc = Sam2VideoProcessor.from_pretrained(model_id)
    masks = {}
    fwd = track(model, proc, frames[seed:], prompt, device)
    masks.update({seed + i: m for i, m in fwd.items()})
    if seed > 0:
        back = track(model, proc, frames[seed::-1], prompt, device)
        masks.update({seed - i: m for i, m in back.items() if i > 0})
    out_dir.mkdir(parents=True, exist_ok=True)
    for i, p in enumerate(paths):
        m = masks.get(i, np.zeros((frames[0].height, frames[0].width), bool))
        Image.fromarray((m > 0).astype(np.uint8) * 255).save(out_dir / p.name)
    print(json.dumps({"frames": len(paths), "seconds": round(time.time() - t0, 1), "model": model_id,
                      "device": device}))


if __name__ == "__main__":
    main()
