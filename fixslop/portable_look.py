"""Portable detectors for `look` on Linux, Windows (and macOS without Swift): the same output as the
Apple Vision helper, from open models that allow commercial use.

- text: RapidOCR (Apache-2.0) with the PaddleOCR PP-OCRv4 Chinese models it ships (Apache-2.0). Reads
  Chinese and Latin script (English, digits, accented letters); not Japanese kana or Korean hangul.
- faces: OpenCV YuNet (OpenCV Apache-2.0, model MIT).
- hands with 21 joints: MediaPipe hand landmarker (Apache-2.0).
- human bodies and animals: MediaPipe object detector, EfficientDet-Lite2 trained on COCO (Apache-2.0).
  One small detector covers both, which is why it is used instead of a pose model.

Models other than the OCR ones are downloaded once into FIXSLOP_MODELS (default ~/.cache/fixslop/models)
from pinned URLs and checked against a sha256. Output per image, all boxes [x, y, w, h] fractions with
the origin at the top left, confidences 0-1:
  {"image", "text": [{text, conf, box}], "hands": [{box, conf, points, joints}], "faces": [{box, conf}],
   "humans": [{box, conf}], "animals": [{label, box, conf}]}
"""

from __future__ import annotations

import contextlib
import hashlib
import math
import os
import tempfile
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

from .media import MediaError

INSTALL_HINT = ("`look` without Apple Vision needs the portable detectors: pip install 'fixslop[look]' "
                "(in a source checkout: pip install -e '.[look]')")

# name: (pinned URL, sha256, file name, licence)
MODELS = {
    "faces": ("https://huggingface.co/opencv/face_detection_yunet/resolve/"
              "3cc26e7f1014a5ee5d74a42acee58bafc9d0a310/face_detection_yunet_2023mar.onnx",
              "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
              "face_detection_yunet_2023mar.onnx", "MIT"),
    "hands": ("https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/"
              "hand_landmarker.task",
              "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1",
              "hand_landmarker.task", "Apache-2.0"),
    "objects": ("https://storage.googleapis.com/mediapipe-models/object_detector/efficientdet_lite2/int8/1/"
                "efficientdet_lite2.tflite",
                "b3f50554cb0ea559e90328845f7d9ba4d13c8bff372914d24e06bc8bb72fa896",
                "efficientdet_lite2.tflite", "Apache-2.0"),
}

# General defaults, not tuned to any one video. Detections are candidates the agent looks at, so the
# thresholds lean towards finding things; the galleries drop repeats.
LONE_CHAR = 0.9       # a single non-Latin character is kept only when read this confidently
FACE_SCORE = 0.7     # YuNet's own demo uses 0.9, which misses profile and small faces; 0.6 fires on hands
FACE_NMS = 0.3
MAX_HANDS = 8         # same cap as the Vision helper
HAND_DETECT = 0.4     # palm detector score (MediaPipe default 0.5)
HAND_PRESENCE = 0.4   # landmark model's "a hand is here" score (default 0.5)
OBJECT_SCORE = 0.4    # person / animal boxes
HAND_PAD = 0.02       # boxes from joints are padded like the Vision helper's (2% of the frame each side)
HAND_SAME = 0.3       # two hand boxes from overlapping tiles overlapping this much (IoU) are one hand
FACE_MARGIN = 0.5     # zoomed tiles read hair and faces as hands: a hand seen only there is dropped when its
                      # centre is within a face box grown by this share of the face's size on every side
COCO_ANIMALS = {"bird", "cat", "dog", "horse", "sheep", "cow", "elephant", "bear", "zebra", "giraffe"}


def models_dir() -> Path:
    return Path(os.environ.get("FIXSLOP_MODELS") or Path.home() / ".cache" / "fixslop" / "models")


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_model(name: str) -> Path:
    """Path of a pinned model, downloading it once and checking its sha256."""
    url, sha, fname, _ = MODELS[name]
    d = models_dir()
    dest = d / fname
    if dest.exists() and _sha256(dest) == sha:
        return dest
    d.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=fname + ".", suffix=".part")
    os.close(fd)
    tmp_path = Path(tmp)
    try:
        try:
            with urllib.request.urlopen(url, timeout=120) as r, open(tmp_path, "wb") as f:
                while chunk := r.read(1 << 20):
                    f.write(chunk)
        except OSError as e:
            raise MediaError(f"could not download the {name} model from {url}: {e}. Download it by hand "
                             f"into {d} (or set FIXSLOP_MODELS)") from e
        got = _sha256(tmp_path)
        if got != sha:
            raise MediaError(f"{name} model from {url} has sha256 {got}, expected {sha}; not used")
        os.replace(tmp_path, dest)
    finally:
        tmp_path.unlink(missing_ok=True)
    return dest


def missing_packages() -> list[str]:
    import importlib.util
    need = {"rapidocr_onnxruntime": "rapidocr-onnxruntime", "cv2": "opencv", "mediapipe": "mediapipe"}
    return [pkg for mod, pkg in need.items() if importlib.util.find_spec(mod) is None]


@contextlib.contextmanager
def _quiet_stderr():
    """MediaPipe's native code logs start-up lines straight to file descriptor 2; hide them while loading."""
    try:
        fd = os.dup(2)
    except OSError:
        yield
        return
    try:
        with open(os.devnull, "w") as null:
            os.dup2(null.fileno(), 2)
            yield
    finally:
        os.dup2(fd, 2)
        os.close(fd)


def hand_tiles(W: int, H: int) -> list[tuple[int, int, int, int, int]]:
    """(x, y, w, h, level): the whole frame (level 0), then squares of the short side (1) and of half the
    short side (2) overlapping by half. The palm detector sees a 192 px copy of what it is given, so a hand
    under ~10% of the frame is found only in a smaller tile. Tiles follow the frame's own size; nothing
    here depends on a particular video."""
    tiles = [(0, 0, W, H, 0)]
    for level, side in ((1, min(W, H)), (2, min(W, H) // 2)):
        if side < 64:
            break
        nx = 1 if W <= side else math.ceil((W - side) / (side / 2)) + 1
        ny = 1 if H <= side else math.ceil((H - side) / (side / 2)) + 1
        for i in range(nx):
            for j in range(ny):
                x = 0 if nx == 1 else round(i * (W - side) / (nx - 1))
                y = 0 if ny == 1 else round(j * (H - side) / (ny - 1))
                t = (x, y, min(side, W), min(side, H))
                if all(u[:4] != t for u in tiles):
                    tiles.append((*t, level))
    return tiles


def _iou(a: list[float], b: list[float]) -> float:
    iw = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    ih = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    union = a[2] * a[3] + b[2] * b[3] - iw * ih
    return iw * ih / union if union > 0 else 0.0


def _box(x0: float, y0: float, x1: float, y1: float) -> list[float]:
    x0, y0 = max(0.0, x0), max(0.0, y0)
    x1, y1 = min(1.0, x1), min(1.0, y1)
    return [round(x0, 4), round(y0, 4), round(max(0.0, x1 - x0), 4), round(max(0.0, y1 - y0), 4)]


class Detectors:
    """Loads every model once; call it on an RGB array."""

    def __init__(self):
        missing = missing_packages()
        if missing:
            raise MediaError(f"{INSTALL_HINT}; missing: {', '.join(missing)}")
        os.environ.setdefault("GLOG_minloglevel", "2")       # MediaPipe / LiteRT start-up chatter
        os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
        import cv2
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision
        from rapidocr_onnxruntime import RapidOCR

        self.cv2, self.mp = cv2, mp
        try:
            cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
        except AttributeError:
            pass
        self.ocr = RapidOCR()
        self.face_path = fetch_model("faces")
        self.faces = None
        self.face_size = None
        run = vision.RunningMode.IMAGE
        hands_model, objects_model = fetch_model("hands").read_bytes(), fetch_model("objects").read_bytes()
        with _quiet_stderr():
            # model bytes, not paths: MediaPipe cannot open paths with non-ASCII characters on Windows
            self.hands = vision.HandLandmarker.create_from_options(vision.HandLandmarkerOptions(
                base_options=BaseOptions(model_asset_buffer=hands_model), running_mode=run,
                num_hands=MAX_HANDS, min_hand_detection_confidence=HAND_DETECT,
                min_hand_presence_confidence=HAND_PRESENCE))
            self.objects = vision.ObjectDetector.create_from_options(vision.ObjectDetectorOptions(
                base_options=BaseOptions(model_asset_buffer=objects_model), running_mode=run,
                score_threshold=OBJECT_SCORE, max_results=-1,
                category_allowlist=["person", *sorted(COCO_ANIMALS)]))
            # the first call on a non-square image logs a harmless projection warning; get it out of the way here
            self.hands.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.zeros((64, 96, 3), np.uint8)))

    def _face_detector(self, w: int, h: int):
        if self.faces is None:
            cv2 = self.cv2
            try:  # from memory where OpenCV supports it (non-ASCII cache paths on Windows)
                buf = np.frombuffer(self.face_path.read_bytes(), np.uint8)
                self.faces = cv2.FaceDetectorYN.create("onnx", buf, np.array([], np.uint8), (w, h),
                                                       FACE_SCORE, FACE_NMS, 5000)
            except (cv2.error, TypeError):
                self.faces = cv2.FaceDetectorYN.create(str(self.face_path), "", (w, h), FACE_SCORE, FACE_NMS, 5000)
        if self.face_size != (w, h):
            self.faces.setInputSize((w, h))
            self.face_size = (w, h)
        return self.faces

    def __call__(self, rgb: np.ndarray) -> dict:
        H, W = rgb.shape[:2]
        bgr = np.ascontiguousarray(rgb[:, :, ::-1])
        out: dict = {"text": [], "hands": [], "faces": [], "humans": [], "animals": []}

        lines, _ = self.ocr(bgr)
        for pts, text, score in lines or []:
            t = text.strip()
            if len(t) < 2 and (t.isascii() or score < LONE_CHAR):
                continue  # a lone letter, digit or square-ish glyph (口, ■) is nearly always a shape or texture
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            out["text"].append({"text": text, "conf": round(float(score), 4),
                                "box": _box(min(xs) / W, min(ys) / H, max(xs) / W, max(ys) / H)})

        _, faces = self._face_detector(W, H).detect(bgr)
        for f in faces if faces is not None else []:
            x, y, w, h = (float(v) for v in f[:4])
            out["faces"].append({"box": _box(x / W, y / H, (x + w) / W, (y + h) / H),
                                 "conf": round(float(f[-1]), 4)})

        image = self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))
        found = []
        for tx, ty, tw, th, level in hand_tiles(W, H):
            tile = image if (tw, th) == (W, H) else self.mp.Image(
                image_format=self.mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb[ty:ty + th, tx:tx + tw]))
            res = self.hands.detect(tile)
            for i, lm in enumerate(res.hand_landmarks):
                joints = [[round(min(1.0, max(0.0, (tx + p.x * tw) / W)), 4),
                           round(min(1.0, max(0.0, (ty + p.y * th) / H)), 4)] for p in lm]
                xs, ys = [j[0] for j in joints], [j[1] for j in joints]
                conf = res.handedness[i][0].score if i < len(res.handedness) and res.handedness[i] else 1.0
                tight = [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]
                found.append((level, float(conf), tight, joints))
        near_face = [[fx - FACE_MARGIN * fw, fy - FACE_MARGIN * fh, fw * (1 + 2 * FACE_MARGIN), fh * (1 + 2 * FACE_MARGIN)]
                     for fx, fy, fw, fh in (f["box"] for f in out["faces"])]
        # one hand is often seen in several tiles: keep the view from the widest tile, then the most confident
        for level, conf, tight, joints in sorted(found, key=lambda h: (h[0], -h[1])):
            if any(_iou(tight, k["_tight"]) > HAND_SAME for k in out["hands"]):
                continue
            cx, cy = tight[0] + tight[2] / 2, tight[1] + tight[3] / 2
            if level == 2 and any(b[0] <= cx <= b[0] + b[2] and b[1] <= cy <= b[1] + b[3] for b in near_face):
                continue
            x, y, w, h = tight
            out["hands"].append({"box": _box(x - HAND_PAD, y - HAND_PAD, x + w + HAND_PAD, y + h + HAND_PAD),
                                 "conf": round(conf, 4), "points": len(joints), "joints": joints, "_tight": tight})
        for hand in out["hands"]:
            del hand["_tight"]

        for d in self.objects.detect(image).detections:
            c = d.categories[0]
            b = d.bounding_box
            box = _box(b.origin_x / W, b.origin_y / H, (b.origin_x + b.width) / W, (b.origin_y + b.height) / H)
            item = {"box": box, "conf": round(float(c.score), 4)}
            if c.category_name == "person":
                out["humans"].append(item)
            else:
                out["animals"].append({"label": c.category_name, **item})
        return out


_DETECTORS: Detectors | None = None


def run_portable(images: list[Path]) -> list[dict]:
    global _DETECTORS
    if _DETECTORS is None:
        _DETECTORS = Detectors()
    results = []
    for p in images:
        try:
            with Image.open(p) as im:
                rgb = np.asarray(im.convert("RGB"))
        except OSError:
            results.append({"image": str(p), "error": "cannot read image"})
            continue
        results.append({"image": str(p), **_DETECTORS(rgb)})
    return results
