"""Agent-driven repair helpers: shot scan, contact sheets, timeline render and verification.

The agent decides what is wrong and which repair to use. This module only does the
parts that must be exact: finding shots, showing frames, assembling the edited
timeline frame-accurately, and proving which frames and audio stayed unchanged.
"""

from __future__ import annotations

import functools
import json
import os
import shutil
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import watermark
from .media import MediaError, VideoInfo, _run, cfr_hint, probe, sha256_file

SCAN_SCHEMA = "fixslop.scan/v1"
EDITS_SCHEMA = "fixslop.edits/v1"
RENDER_SCHEMA = "fixslop.render/v1"
VERIFY_SCHEMA = "fixslop.verify/v1"

# Every lossless encode uses identical settings so pieces can be concatenated by stream copy.
FFV1 = ["-c:v", "ffv1", "-level", "3", "-g", "1", "-slices", "4", "-slicecrc", "1"]
FADE_MS = 8.0


def _store(pix_fmt: str) -> str:
    """Pixel format the lossless pieces and master keep: FFV1 has no yuvj (full-range) formats, and letting
    ffmpeg pick would squeeze full range into limited, so no kept frame would stay byte-identical. The
    same bytes go into the matching yuv format, labelled full range."""
    return "yuv" + pix_fmt[4:] if pix_fmt.startswith("yuvj") else pix_fmt


# ---------------------------------------------------------------- basics

def count_packets(path: str | Path) -> int:
    """Video packets, without decoding. Equals the frame count for the FFV1 files fixslop writes itself;
    for outside files use count_frames."""
    out = _run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
                "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(path)]).stdout
    return int(out.decode().strip().split(",")[0])


def _frames_cache() -> Path:
    if os.environ.get("FIXSLOP_CACHE_DIR"):
        return Path(os.environ["FIXSLOP_CACHE_DIR"]) / "frames.json"
    root = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return Path(root) / "fixslop" / "frames.json"


def _cache_key(path: Path) -> str:
    st = path.stat()
    return f"{path.resolve()}|{st.st_size}|{st.st_mtime_ns}"


def remember_frames(path: str | Path, n: int) -> None:
    """Record a decoded frame count (scan decodes every frame anyway), so later commands skip the decode."""
    try:
        cache = _frames_cache()
        data = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
        data[_cache_key(Path(path))] = int(n)
        if len(data) > 500:  # keep the newest entries
            data = dict(list(data.items())[-500:])
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(cache)
    except (OSError, ValueError):
        pass  # a cache only: a read-only home or a broken file just means decoding again


def count_frames(path: str | Path) -> int:
    """Frames that actually decode, the numbering scan, render and verify all use. Packets can be more:
    an MP4 edit list that starts mid-GOP, or a stream cut from TS on a non-keyframe, keeps packets that
    never show. Decoding is slow on long videos, so the count is cached per file (path, size, mtime)."""
    path = Path(path)
    try:
        key = _cache_key(path)
        cache = _frames_cache()
        if cache.exists():
            hit = json.loads(cache.read_text(encoding="utf-8")).get(key)
            if isinstance(hit, int):
                return hit
    except (OSError, ValueError):
        key = None
    out = _run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
                "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(path)]).stdout
    n = int(out.decode().strip().split(",")[0])
    if key:
        remember_frames(path, n)
    return n


def _fps_str(fps: Fraction) -> str:
    return f"{fps.numerator}/{fps.denominator}"


def _font(size: int) -> ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow without sized default font
        return ImageFont.load_default()


# Fonts with Chinese, Japanese and Korean glyphs, for labels the default font would draw as boxes (shot
# labels in `compare` may be character names). FIXSLOP_FONT points at any other .ttf/.ttc/.otf.
_CJK_FONTS = [
    "/System/Library/Fonts/Hiragino Sans GB.ttc", "/System/Library/Fonts/STHeiti Medium.ttc",   # macOS
    "/System/Library/Fonts/PingFang.ttc", "/Library/Fonts/Arial Unicode.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",                                  # Debian, Ubuntu
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",                                       # Arch
    "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc",                                # Fedora
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    *(str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / n)                         # Windows
      for n in ("msyh.ttc", "simhei.ttf", "simsun.ttc", "YuGothM.ttc", "malgun.ttf")),
]


@functools.lru_cache(maxsize=1)
def _cjk_font_path() -> str | None:
    cands = [os.environ.get("FIXSLOP_FONT", ""), *_CJK_FONTS]
    for c in cands:
        if c and Path(c).is_file():
            return c
    if shutil.which("fc-match"):  # other Linux layouts
        try:
            out = subprocess.run(["fc-match", "-f", "%{file}", ":lang=zh"], capture_output=True, text=True,
                                 timeout=10).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            out = ""
        if out and Path(out).is_file():
            return out
    return None


def _font_for(text: str, font: ImageFont.ImageFont) -> ImageFont.ImageFont:
    """The default font for plain ASCII; a CJK-capable one at the same size for anything else, or the default
    font again when the system has none (those characters then show as boxes; the label's frame numbers
    still read)."""
    if text.isascii():
        return font
    path = _cjk_font_path()
    if not path:
        return font
    try:
        return ImageFont.truetype(path, int(getattr(font, "size", 16)))
    except OSError:
        return font


def _sec(frame: int, fps: Fraction) -> float:
    return round(float(frame / fps), 3)


def _require_cfr(info: VideoInfo, path="in.mp4") -> None:
    if info.variable_frame_rate:
        raise MediaError(f"variable frame rate input; {cfr_hint(path, info)}")


# ---------------------------------------------------------------- scan

def _frame_digests(path: Path) -> list[str]:
    """Read the pixel hashes from ffmpeg's framemd5, ignoring timestamps."""
    return [line.rsplit(",", 1)[1].strip() for line in path.read_text(encoding="utf-8").splitlines()
            if line and not line.startswith("#")]


def scan_signals(path: str | Path, threshold: float = 6.0, roi: list[float] | None = None,
                 *, check_repeats: bool = False) -> dict:
    """One decode for proxy cuts, black and frozen spans (seconds), and optional exact repeats.
    Hash all planes before scaling. A small moving subject can disappear in the grey proxy."""
    src = str(Path(path).resolve())
    info = probe(path)
    crop = _crop_expr(roi)
    rw = info.width * (roi[2] if roi else 1.0)
    rh = info.height * (roi[3] if roi else 1.0)
    tw = 64
    th = max(2, round(rh * tw / max(rw, 1.0) / 2) * 2)
    with tempfile.TemporaryDirectory() as tmp:
        branch = "split[full][proxy];[proxy]" if check_repeats else ""
        hashes = ["-map", "[full]", "-fps_mode", "passthrough", "-f", "framemd5", "full.md5"] if check_repeats else []
        _run(["ffmpeg", "-v", "error", "-i", src, "-filter_complex",
              f"[0:v:0]{crop}{branch}scale=320:-2,split[a][b];[a]scdet=threshold={threshold},blackdetect=d=0.04:pix_th=0.10:pic_th=0.95,"
              "freezedetect=n=0.002:d=0.4,metadata=mode=print:file=sig.txt[s];"
              f"[b]scale={tw}:{th},format=gray[t]",
              "-map", "[s]", "-f", "null", "-", "-map", "[t]", "-fps_mode", "passthrough", "-f", "rawvideo", "thumbs.raw",
              *hashes],
             cwd=tmp)
        thumbs = np.fromfile(Path(tmp) / "thumbs.raw", np.uint8)
        if len(thumbs) % (tw * th):
            raise MediaError("incomplete scan thumbnail")
        thumbs = thumbs.reshape(-1, th, tw)
        repeats = []
        if check_repeats:
            digests = _frame_digests(Path(tmp) / "full.md5")
            if len(digests) != len(thumbs):
                raise MediaError("frame hashes and scan thumbnails disagree on frame count")
            repeats = [i for i in range(1, len(digests)) if digests[i] == digests[i - 1]]
        cuts, frame = [], None
        black, freeze = [], []
        for line in (Path(tmp) / "sig.txt").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("frame:"):
                frame = int(line.split()[0].split(":")[1])
            elif line.startswith("lavfi.scd.time") and frame:
                cuts.append(frame)
            elif line.startswith("lavfi.black_start="):
                black.append([float(line.split("=")[1]), None])
            elif line.startswith("lavfi.black_end=") and black:
                black[-1][1] = float(line.split("=")[1])
            elif line.startswith("lavfi.freezedetect.freeze_start="):
                freeze.append([float(line.split("=")[1]), None])
            elif line.startswith("lavfi.freezedetect.freeze_end=") and freeze:
                freeze[-1][1] = float(line.split("=")[1])
    return {"cuts": sorted(set(cuts)), "black": black, "freeze": freeze, "thumbs": thumbs,
            **({"repeated_frame_indices": repeats} if check_repeats else {})}


def hidden_cuts(thumbs: np.ndarray, known: list[int]) -> list[int]:
    """Cuts scdet misses because a static title bar, captions or a frame cover much of the picture:
    look only at pixels that change during the video, for a one-frame spike in difference."""
    if len(thumbs) < 6:
        return []
    t = thumbs.astype(np.float32)
    moving = t.std(axis=0) > 3.0          # static overlays never change
    if moving.mean() < 0.05:
        return []
    d = np.abs(np.diff(t, axis=0))[:, moving].mean(axis=1)   # d[i]: change from frame i to i+1
    out = []
    for i in range(1, len(d) - 1):
        c = i + 1
        if any(abs(c - k) <= 2 for k in known):
            continue
        local = np.median(d[max(0, i - 12):i + 13])
        if d[i] > 8 and d[i] > 4 * max(local, 1.0) and d[i] > 2.5 * max(d[i - 1], d[i + 1]):
            out.append(c)
    return out


def _shifted_diff(x: np.ndarray, y: np.ndarray, reach: int = 6) -> tuple[float, float]:
    """Mean difference of two thumbnails as they are, and after the best small shift."""
    x, y = x.astype(np.float32), y.astype(np.float32)
    plain = float(np.abs(x - y).mean())
    best = plain
    h, w = x.shape
    for dy in range(-reach, reach + 1):
        for dx in range(-reach, reach + 1):
            xs = x[max(0, dy):h + min(0, dy), max(0, dx):w + min(0, dx)]
            ys = y[max(0, -dy):h + min(0, -dy), max(0, -dx):w + min(0, -dx)]
            best = min(best, float(np.abs(xs - ys).mean()))
    return plain, best


def short_shot_kind(thumbs: np.ndarray, a: int, b: int) -> str:
    """What a 1-2 frame shot is: a white/black flash transition, the neighbouring picture jumped
    sideways or zoomed for a frame (a glitch inside one shot), or a real very short shot."""
    seg = thumbs[a:b + 1].astype(np.float32)
    if len(seg) and seg.mean() > 200:
        return "white flash (a transition, usually intended)"
    if len(seg) and seg.mean() < 25:
        return "black flash (a transition, usually intended)"
    for nb in (a - 1, b + 1):
        if 0 <= nb < len(thumbs):
            plain, best = _shifted_diff(thumbs[a], thumbs[nb])
            if best < 6 and best < 0.4 * plain:
                return (f"the picture of f{nb} shifted for a frame (a jump inside one shot, not a cut): "
                        "HOLD a neighbour, repairs.md recipe 12")
    if a == 0 or b == len(thumbs) - 1:
        return "one-sided boundary at the clip edge. Check for continuous motion before calling a splice (E4)"
    return "very short shot. Check for a deliberate transition, continuous motion or a stray frame (E4)"


def detect_cuts(path: str | Path, threshold: float = 6.0, roi: list[float] | None = None) -> list[int]:
    """Frame indices where a new shot starts (scdet on a small proxy)."""
    return scan_signals(path, threshold, roi=roi)["cuts"]


def extract_frames(path: str | Path, frames: list[int], width: int, dest: Path,
                   box: list[float] | None = None) -> dict[int, Path]:
    """Decode the given frame indices once, scaled to `width`, as JPEGs."""
    wanted = sorted(set(frames))
    dest.mkdir(parents=True, exist_ok=True)
    if not wanted:
        return {}
    expr = "+".join(f"eq(n\\,{n})" for n in wanted)
    _run(["ffmpeg", "-v", "error", "-y", "-i", str(path), "-map", "0:v:0", "-vf",
          f"select='{expr}',{_crop_expr(box)}scale={width}:-2", "-fps_mode", "passthrough", "-q:v", "3",
          "-start_number", "0", str(dest / "x%06d.jpg")])
    files = sorted(dest.glob("x*.jpg"))
    if len(files) != len(wanted):
        raise MediaError(f"expected {len(wanted)} frames (up to f{wanted[-1]}), decoded {len(files)}")
    result = {}
    for n, f in zip(wanted, files):
        target = dest / f"f{n:06d}.jpg"
        f.replace(target)
        result[n] = target
    return result


def _crop_expr(box: list[float] | None) -> str:
    if not box:
        return ""
    x, y, w, h = box
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 - x + 1e-9 and 0 < h <= 1 - y + 1e-9):
        raise ValueError("box must be x,y,w,h fractions inside the frame")
    return f"crop=trunc(iw*{w}/2)*2:trunc(ih*{h}/2)*2:trunc(iw*{x}):trunc(ih*{y}),"


def _labelled(img: Image.Image, text: str, font: ImageFont.ImageFont) -> Image.Image:
    bar = 26
    out = Image.new("RGB", (img.width, img.height + bar), (20, 20, 20))
    out.paste(img, (0, bar))
    ImageDraw.Draw(out).text((6, 4), text, fill=(240, 240, 240), font=_font_for(text, font))
    return out


# What a vision model reads without shrinking (Claude: 1568 px on the long side, about 1.15 MP). An image costs about
# its pixel count (~750 px per token), so a sheet is built to this size and no bigger: a larger one costs the same
# and comes in shrunk, labels unreadable.
SHEET_SIDE, SHEET_PIX, PIX_PER_TOKEN, BAR = 1568, 1_150_000, 750, 26


def fit_tile_width(aspect: float, cols: int, rows: int, max_w: int, gap: int = 4, bar: int = BAR) -> int:
    """Widest tile (height = aspect * width, plus a label bar) such that a cols x rows sheet fits one model image."""
    by_w = (SHEET_SIDE - (cols - 1) * gap) / cols
    by_h = ((SHEET_SIDE - (rows - 1) * gap) / rows - bar) / aspect
    per = SHEET_PIX / (cols * rows)          # aspect*w^2 + bar*w <= per
    by_area = (-bar + (bar * bar + 4 * aspect * per) ** 0.5) / (2 * aspect)
    return max(16, int(min(max_w, by_w, by_h, by_area)))


def fit_frame_width(width: int, height: int) -> int:
    """Width for a single frame so it fits one model image unshrunk."""
    s = min(1.0, SHEET_SIDE / max(width, height), (SHEET_PIX / (width * height)) ** 0.5)
    return max(2, int(width * s) // 2 * 2)


def image_tokens(path: str | Path) -> int:
    with Image.open(path) as im:
        w, h = im.size
    s = min(1.0, SHEET_SIDE / max(w, h), (SHEET_PIX / (w * h)) ** 0.5)
    return round(w * h * s * s / PIX_PER_TOKEN)


def image_cost(base: Path, groups: dict[str, list[str]]) -> dict[str, dict]:
    """Files and rough tokens for each group of review images, so a reader can plan what to open."""
    return {k: {"files": len(v), "tokens": sum(image_tokens(base / f) for f in v)} for k, v in groups.items() if v}


def cost_line(cost: dict[str, dict]) -> str:
    parts = [f"{k} {v['files']} ~{round(v['tokens'] / 1000, 1):g}k" for k, v in cost.items()]
    return f"Image cost (files, tokens): {'; '.join(parts)}; total ~{round(sum(v['tokens'] for v in cost.values()) / 1000, 1):g}k"


def _fit(img: Image.Image, w: int) -> Image.Image:
    return img if img.width == w else img.resize((w, max(2, round(img.height * w / img.width))), Image.LANCZOS)


def _grid(tiles: list[Image.Image], cols: int, gap: int = 4, max_w: int | None = None) -> Image.Image:
    """Tiles in a grid; with `max_w`, drop columns (never shrink tiles) so the sheet is not downscaled when viewed."""
    if max_w:
        tw = max(t.width for t in tiles)
        cols = max(1, min(cols, (max_w + gap) // (tw + gap)))
    rows = (len(tiles) + cols - 1) // cols
    w = max(t.width for t in tiles)
    h = max(t.height for t in tiles)
    sheet = Image.new("RGB", (cols * w + (cols - 1) * gap, rows * h + (rows - 1) * gap), (0, 0, 0))
    for i, t in enumerate(tiles):
        sheet.paste(t, ((i % cols) * (w + gap), (i // cols) * (h + gap)))
    return sheet


def audio_marks(path: str | Path, info: VideoInfo, fps: Fraction, curve: dict | None = None) -> dict:
    """Approximate onsets (for cutting on the beat) and quiet gaps (for cutting between lines).
    If `curve` is a dict, it receives the loudness curve (dB per 10 ms) for plotting and checks."""
    if not info.has_audio:
        return {}
    sr, hop, n_fft = 8000, 80, 512
    raw = _run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", str(sr),
                "-f", "s16le", "-"]).stdout
    x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    if len(x) < n_fft * 4:
        return {}
    padded = np.pad(x, (n_fft // 2, n_fft // 2))
    windows = np.lib.stride_tricks.sliding_window_view(padded, n_fft)[::hop]
    mag = np.abs(np.fft.rfft(windows * np.hanning(n_fft), axis=1))
    flux = np.concatenate([[0.0], np.maximum(np.diff(np.log1p(mag * 10), axis=0), 0).sum(axis=1)])
    med = float(np.median(flux))
    mad = float(np.median(np.abs(flux - med))) + 1e-9
    peak_norm = float(flux.max()) or 1.0
    onsets, last = [], -10**9
    for i in range(1, len(flux) - 1):
        lo, hi = max(0, i - 5), min(len(flux), i + 6)
        if flux[i] >= flux[lo:hi].max() and flux[i] > med + 4 * mad and i - last >= 10:
            t = i * hop / sr
            onsets.append({"t": round(t, 3), "frame": info.frame_at(t, nearest=True), "strength": round(float(flux[i]) / peak_norm, 2)})
            last = i
    rms = np.sqrt(np.mean(windows ** 2, axis=1)) + 1e-9
    db = 20 * np.log10(rms)
    if curve is not None:
        curve.update(db=db, step_s=hop / sr, peak=float(np.abs(x).max()), seconds=len(x) / sr)
    quiet = db < max(-45.0, float(np.percentile(db, 95)) - 35.0)
    gaps, start = [], None
    for i, q in enumerate(np.append(quiet, False)):
        if q and start is None:
            start = i
        elif not q and start is not None:
            if i - start >= 15:
                gaps.append([round(start * hop / sr, 3), round(i * hop / sr, 3)])
            start = None
    tempo = None
    centered = flux - flux.mean()
    ac = np.correlate(centered, centered, mode="full")[len(centered) - 1:]
    lo, hi = int(0.33 * sr / hop), int(1.0 * sr / hop)
    if len(ac) > hi and ac[0] > 0:
        lag = lo + int(np.argmax(ac[lo:hi]))
        # A peak on the edge of the search range is not a tempo, just the clamp.
        if lo < lag < hi - 1 and ac[lag] / ac[0] > 0.1:
            tempo = round(60.0 * sr / hop / lag, 1)
    return {"onsets": onsets, "quiet_gaps": gaps, "tempo_bpm_estimate": tempo,
            "note": "approximate; confirm by listening before cutting"}


def _sample_frames(a: int, b: int, fps: Fraction, every: float, cap: int, ends: bool = True) -> list[int]:
    """Frames spaced `every` seconds across a..b; with ends, first and last are always included."""
    if not ends:  # centred samples, e.g. the middle frame of a short shot
        count = max(1, min(cap, int(round((b - a + 1) / float(fps) / every))))
        return [a + int((i + 0.5) * (b - a + 1) / count) for i in range(count)]
    count = min(cap, max(2, int(round((b - a) / float(fps) / every)) + 1))
    return sorted({a + round(i * (b - a) / (count - 1)) for i in range(count)})


def motion_peaks_in_shot(step: np.ndarray, a: int, b: int, fps: Fraction, cap: int = 6) -> list[int]:
    """Frames inside shot a..b where sustained visual motion peaks (gestures, turns, object handling).
    Smoothing over ~0.25 s averages out 2:1 / 3:2 frame-repeat judder so only real motion peaks stand out."""
    if b - a < 12 or a >= len(step):
        return []
    seg = step[a:min(b, len(step))].astype(np.float64)
    if len(seg) < 6:
        return []
    win = max(3, int(round(0.25 * float(fps))) | 1)
    pad = win // 2
    smooth = np.convolve(np.pad(seg, pad, mode="edge"), np.ones(win) / win, mode="valid")[:len(seg)]
    med = float(np.median(smooth))
    thr = max(0.6, med * 1.45, med + 0.45)
    min_sep = max(3, int(round(0.75 * float(fps))))
    edge = max(1, int(round(0.15 * float(fps))))
    order = [int(j) for j in np.argsort(smooth)[::-1] if edge <= j < len(smooth) - edge and smooth[j] >= thr]
    chosen: list[int] = []
    for j in order:
        f = a + j
        if all(abs(f - c) >= min_sep for c in chosen):
            chosen.append(f)
            if len(chosen) >= cap:
                break
    return sorted(chosen)


def scan(input_path: str | Path, out_dir: str | Path, threshold: float = 6.0, width: int = 480,
         every: float = 1.0, add_cuts: list[int] | None = None, roi: list[float] | None = None) -> dict:
    """Read-only: shots, contact sheets (one frame per `every` seconds + motion peaks), high-res detail
    frames, overview pages, audio marks."""
    src = Path(input_path)
    out = Path(out_dir)
    info = probe(src)
    pkt_n = count_packets(src)
    fps = info.fps
    signals = scan_signals(src, threshold, roi=roi, check_repeats=True)
    thumbs = signals["thumbs"]
    n = len(thumbs) if len(thumbs) > 0 else count_frames(src)
    if info.frame_times and len(info.frame_times) != n + 1:
        raise MediaError("decoded frames and presentation timestamps disagree on frame count")
    remember_frames(src, n)
    tf = thumbs.astype(np.float32)
    repeat = np.zeros(len(thumbs), bool)          # repeat[i]: frame i is a copy of frame i-1
    reps = signals["repeated_frame_indices"]
    repeat[reps] = True
    # After a repeated frame the motion step doubles, and scdet can call that a cut: keep such a
    # cut only if the picture really changed (not just moved a little further).
    raw_cuts = signals["cuts"]
    step = np.abs(np.diff(tf, axis=0)).mean(axis=(1, 2)) if len(tf) > 1 else np.zeros(0)  # step[i]: i -> i+1

    def only_motion(c: int) -> bool:
        if not (2 <= c < len(thumbs)) or not repeat[c - 1]:
            return False
        win = [step[i] for i in range(max(0, c - 12), min(len(step), c + 12))
               if i != c - 1 and not repeat[i + 1] and i + 1 not in raw_cuts]
        return bool(win) and step[c - 1] <= 2.5 * float(np.median(win))
    cuts = [c for c in raw_cuts if not only_motion(c)]
    false_cuts = sorted(set(raw_cuts) - set(cuts))
    cuts = sorted(set(cuts) | set(add_cuts or []))
    maybe_cuts = hidden_cuts(thumbs, cuts)
    bounds = [0] + [c for c in cuts if 0 < c < n] + [n]
    shots = []
    for i in range(len(bounds) - 1):
        a, b = bounds[i], bounds[i + 1] - 1
        peaks = motion_peaks_in_shot(step, a, b, fps)
        shots.append({"id": f"S{i + 1:03d}", "start_frame": a, "end_frame": b,
                      "start_s": info.seconds_at(a), "end_s": info.seconds_at(b + 1), "frames": b - a + 1,
                      "motion_peaks": peaks})
    picks, detail_picks = {}, {}
    near_shot = max(2, int(round(0.3 * float(fps))))
    near_detail = max(3, int(round(0.6 * float(fps))))
    for s in shots:
        a, b, peaks = s["start_frame"], s["end_frame"], s["motion_peaks"]
        shot_cap = max(12, int(round((b - a) / float(fps) / max(every, 0.1))) + 2)
        base = _sample_frames(a, b, fps, every, cap=shot_cap)
        picks[s["id"]] = sorted(set(base) | {p for p in peaks if all(abs(p - x) >= near_shot for x in base)})
        # Detail frames every 2 s (no 6-frame dilution on long shots), at least 2 for shots >= 0.5 s,
        # plus motion peaks that fall inside gaps between regular detail frames.
        d_every = 2.0 if s["frames"] < float(fps) / 2 else min(2.0, s["frames"] / float(fps) / 2)
        d_cap = max(6, int(round(s["frames"] / float(fps) / 2.0)) + 2)
        d_base = sorted(set(_sample_frames(a, b, fps, d_every, cap=d_cap, ends=False)))
        for p in peaks:
            if all(abs(p - x) >= near_detail for x in d_base):
                d_base.append(p)
        detail_picks[s["id"]] = sorted(d_base)
    # Timeline rows: 6 frames spread evenly over each shot itself, however short.
    six = {s["id"]: sorted({s["start_frame"] + round(i * (s["frames"] - 1) / 5) for i in range(6)}) for s in shots}
    detail_width = fit_frame_width(info.width, info.height + 2 * BAR)
    # Two frames either side of every cut: captions that spill across a cut, flash frames, jump cuts.
    cut_picks = [[f for f in range(c - 2, c + 2) if 0 <= f < n] for c in bounds[1:-1]]
    with tempfile.TemporaryDirectory() as tmp:
        imgs = extract_frames(src, sorted({f for v in [*picks.values(), *cut_picks, *six.values()] for f in v}),
                              width, Path(tmp) / "s")
        big = extract_frames(src, [f for v in detail_picks.values() for f in v], detail_width, Path(tmp) / "d")
        font = _font(16)
        (out / "shots").mkdir(parents=True, exist_ok=True)
        (out / "detail").mkdir(parents=True, exist_ok=True)
        overview_tiles, rows = [], []
        per_shot_page = 18
        aspect = info.height / info.width
        shot_w = fit_tile_width(aspect, 6, 3, width)
        over_w = fit_tile_width(aspect, 4, 6, width)
        for s in shots:
            peak_set = set(s["motion_peaks"])
            tiles = [_labelled(_fit(Image.open(imgs[f]).convert("RGB"), shot_w),
                               f"{s['id']}  f{f}  {info.seconds_at(f):.2f}s{' *' if f in peak_set else ''}", font)
                     for f in picks[s["id"]]]
            shot_sheets = []
            for p in range(0, len(tiles), per_shot_page):
                chunk = tiles[p:p + per_shot_page]
                suffix = "" if p == 0 else f"_{p // per_shot_page + 1:02d}"
                sheet = out / "shots" / f"{s['id']}{suffix}.jpg"
                _grid(chunk, cols=min(6, len(chunk))).save(sheet, quality=88)
                shot_sheets.append(sheet.relative_to(out).as_posix())
            s["sheet"] = shot_sheets[0]
            if len(shot_sheets) > 1:
                s["sheets"] = shot_sheets
            s["detail"] = []
            for f in detail_picks[s["id"]]:
                dest = out / "detail" / f"{s['id']}_f{f:06d}.jpg"
                _labelled(Image.open(big[f]).convert("RGB"),
                          f"{s['id']}  f{f}  {info.seconds_at(f):.2f}s{' *' if f in peak_set else ''}",
                          _font(24)).save(dest, quality=90)
                s["detail"].append(dest.relative_to(out).as_posix())
            row = [Image.open(imgs[f]).convert("RGB") for f in six[s["id"]]]
            tw = 240 if info.width >= info.height else 150
            row = [im.resize((tw, max(2, round(im.height * tw / im.width)))) for im in row]
            small = _font(13)
            rows.append(_labelled(_grid(row + [Image.new("RGB", row[0].size)] * (6 - len(row)), cols=6, gap=2),
                                  f"{s['id']}  {s['start_s']:.2f}-{s['end_s']:.2f}s  f{s['start_frame']}-{s['end_frame']}  "
                                  f"({len(row)} of {s['frames']} frames, evenly spaced)", small))
            mid = picks[s["id"]][len(picks[s["id"]]) // 2]
            overview_tiles.append(_labelled(_fit(Image.open(imgs[mid]).convert("RGB"), over_w),
                                            f"{s['id']} {s['start_s']:.1f}-{s['end_s']:.1f}s", font))
        pages = []
        for p in range(0, len(overview_tiles), 24):
            page = out / f"overview_{p // 24 + 1:02d}.jpg"
            _grid(overview_tiles[p:p + 24], cols=4).save(page, quality=85)
            pages.append(page.relative_to(out).as_posix())
        timeline = []   # several shots per page, so a whole stretch of the video is one image
        per = max(1, min(SHEET_SIDE // (rows[0].height + 4), SHEET_PIX // (rows[0].width * (rows[0].height + 4)))) if rows else 1
        for p in range(0, len(rows), per):
            page = out / f"timeline_{p // per + 1:02d}.jpg"
            _grid(rows[p:p + per], cols=1).save(page, quality=85)
            timeline.append(page.relative_to(out).as_posix())
        cut_pages = []
        # 6 cuts a page for landscape video, 3 for portrait; tiles sized so the page is one unshrunk model image
        per_page = 6 if info.width >= info.height else 3
        cut_w = fit_tile_width(aspect, 4, per_page, width)
        for p in range(0, len(cut_picks), per_page):
            tiles = []
            for i, fr in enumerate(cut_picks[p:p + per_page]):
                c = bounds[p + i + 1]
                row = [_labelled(_fit(Image.open(imgs[f]).convert("RGB"), cut_w),
                                 f"{'|' if f == c else ''}f{f} {info.seconds_at(f):.2f}s", font) for f in fr]
                row += [Image.new("RGB", row[0].size)] * (4 - len(row))
                tiles += row
            page = out / f"cuts_{p // per_page + 1:02d}.jpg"
            _grid(tiles, cols=4).save(page, quality=85)
            cut_pages.append(page.relative_to(out).as_posix())
    curve: dict = {}
    audio = audio_marks(src, info, fps, curve)
    for onset in audio.get("onsets", []):
        onset["frame"] = min(onset["frame"], n - 1)
    warnings: list[str] = []
    if info.variable_frame_rate:
        clock = (f"using presentation timestamps (header {info.reported_fps} fps, measured {float(fps):.4g} fps)"
                 if info.frame_times else "frame times are approximate")
        warnings.append(f"variable frame rate, {clock}. Before editing, {cfr_hint(src, info)}")
    if pkt_n != n:
        warnings.append(f"stream lists {pkt_n} packets, decoded {n} frames (0-{n - 1}); frame numbers follow decoded frames")
    warnings += audio_warnings(curve, shots, fps, info.seconds_at(n)) if curve else []
    if info.has_audio:
        audio["loudness"] = loudness(src)
        warnings += loudness_warnings(audio["loudness"])
    audio_sheet = None
    if curve:
        audio_sheet = out / "audio.png"
        draw_audio(curve, shots, audio, audio_sheet)
        audio_sheet = audio_sheet.relative_to(out).as_posix()
    elif not info.has_audio:
        warnings.append("no audio track")
    end_s = info.seconds_at(n)
    for a, b in signals["black"]:
        b = end_s if b is None else b
        where = "at the start" if a < 0.05 else "at the end" if b > end_s - 0.05 else "mid-video"
        warnings.append(f"black frames {a:.2f}-{b:.2f}s ({where}): fade, flash or a bad splice? (T/E14)")
    for a, b in signals["freeze"]:
        b = end_s if b is None else b
        warnings.append(f"frozen picture {a:.2f}-{b:.2f}s ({b - a:.2f}s): intended hold or a stalled clip? (T4)")
    for s in shots:
        if s["frames"] <= 2:
            s["short_kind"] = short_shot_kind(thumbs, s["start_frame"], s["end_frame"])
            warnings.append(f"{s['id']} is {s['frames']} frame(s) at f{s['start_frame']}: {s['short_kind']}")
    if len(reps) >= 10 and len(reps) >= 0.1 * len(thumbs):
        gaps = np.diff(reps)
        period = int(np.bincount(gaps).argmax())
        scope = " in the selected region" if roi else ""
        hint = (f"Most repeats are {period} frames apart. Check for padded cadence before using repairs.md recipe 14"
                if period > 1 and (gaps == period).mean() > 0.6 else
                "Check for intentional holds or visible stalls (T4)")
        warnings.append(f"{len(reps)} of {len(thumbs)} frames match the previous frame{scope}. {hint}")
    if false_cuts:
        warnings.append(f"ignored {len(false_cuts)} cut(s) right after repeated frames that were only motion: "
                        f"{', '.join(map(str, false_cuts[:12]))}")
    if maybe_cuts:
        warnings.append(f"possible cuts the detector missed (static titles or captions can hide them): frames "
                        f"{', '.join(map(str, maybe_cuts))}. Check with frames --range c-3-c+2; if real, rescan with "
                        f"--add-cuts {','.join(map(str, maybe_cuts))}")
    report = {
        "schema": SCAN_SCHEMA,
        "input": {"path": str(src), "sha256": sha256_file(src), "width": info.width, "height": info.height,
                  "fps": _fps_str(fps), "frames": n, "seconds": info.seconds_at(n), "pix_fmt": info.pix_fmt,
                  "has_audio": info.has_audio, "variable_frame_rate": info.variable_frame_rate,
                  **({"reported_fps": _fps_str(info.reported_fps), "time_source": "presentation_timestamps"}
                     if info.frame_times else {})},
        **({"frame_times": list(info.frame_times)} if info.frame_times else {}),
        **({"roi": [round(float(v), 4) for v in roi]} if roi else {}),
        "shots": shots,
        "overview": pages,
        "cut_sheets": cut_pages,
        "timeline_sheets": timeline,
        "audio": audio,
        "audio_sheet": audio_sheet,
        "possible_missed_cuts": maybe_cuts,
        "image_cost": image_cost(out, {
            "timeline": timeline, "overview": pages, "cuts": cut_pages,
            "audio": [audio_sheet] if audio_sheet else [],
            "shots": [x for s in shots for x in s.get("sheets", [s["sheet"]])],
            "detail": [x for s in shots for x in s["detail"]]}),
        "repeated_frames": len(reps),
        "repeated_frame_indices": reps,
        "warnings": warnings,
    }
    (out / "scan.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def loudness(path: str | Path) -> dict | None:
    """Integrated loudness (LUFS), loudness range and true peak, from ffmpeg's EBU R128 meter."""
    proc = _run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0", "-af", "ebur128=peak=true",
                 "-f", "null", "-"], check=False)
    text = proc.stderr.decode("utf-8", "replace")
    i = text.rfind("Integrated loudness:")
    if i < 0:
        return None
    tail = text[i:]
    import re
    num = lambda key: (lambda m: float(m.group(1)) if m else None)(re.search(key + r":\s+(-?[\d.]+|-inf)", tail))
    return {"integrated_lufs": num("I"), "range_lu": num("LRA"), "true_peak_dbfs": num("Peak")}


def loudness_warnings(ld: dict | None) -> list[str]:
    """Loudness numbers are prompts to listen, not defects: short-video music is often mastered loud
    and sounds fine. Only what is heard (distortion, music drowning speech) becomes S9/S10."""
    if not ld or ld["integrated_lufs"] is None:
        return []
    out, i, tp = [], ld["integrated_lufs"], ld["true_peak_dbfs"]
    if i < -24:
        out.append(f"overall loudness {i:.1f} LUFS is quiet (platforms play around -14 to -16): listen; if it "
                   "really is hard to hear, an AUDIO gain fix (repairs.md recipe 11, S10). Otherwise a note")
    elif i > -9:
        out.append(f"overall loudness {i:.1f} LUFS is loud by the number: listen; platforms turn it down. "
                   "A problem only if it sounds distorted or harsh (S9); otherwise a note")
    if tp is not None and tp > -0.5:
        out.append(f"true peak {tp:+.1f} dBFS is near full scale: listen to the loudest parts; a problem only "
                   "if crackle or distortion is audible (S9), otherwise a note")
    return out


def audio_warnings(curve: dict, shots: list[dict], fps: Fraction, video_s: float) -> list[str]:
    """Things worth listening to: abrupt level changes at cuts, dropouts, clipping, short audio."""
    db, step = curve["db"], curve["step_s"]
    out = []
    win = max(1, int(round(0.15 / step)))
    floor = float(np.percentile(db, 95)) - 35.0
    for s in shots[1:]:
        i = int(round(s["start_s"] / step))
        before, after = db[max(0, i - win):i], db[i:i + win]
        if len(before) < win or len(after) < win:
            continue
        b, a = float(np.mean(before)), float(np.mean(after))
        if abs(a - b) >= 12 and max(a, b) > floor:
            out.append(f"audio level {'drops' if a < b else 'jumps'} {abs(a - b):.0f} dB at the cut into "
                       f"{s['id']} ({s['start_s']:.2f}s): a line or sound starting with the shot is normal; "
                       "an abrupt stop or start mid-sound is not")
    loud = db > floor
    if loud.any():
        first, last = int(np.argmax(loud)), len(loud) - 1 - int(np.argmax(loud[::-1]))
        run = 0
        for i in range(first, last + 1):
            run = run + 1 if not loud[i] else 0
            if run * step >= 0.8 and (i + 1 > last or loud[i + 1]):
                out.append(f"audio drops out for {run * step:.1f}s at {(i - run + 1) * step:.2f}s "
                           "(a pause or a sound fading out is normal; a missing line or sound effect is not)")
    if curve["peak"] >= 0.999:
        out.append("audio samples hit full scale: possible clipping, listen for distortion")
    if curve["seconds"] < video_s - 0.2:
        out.append(f"audio ends {video_s - curve['seconds']:.2f}s before the video")
    return out


def draw_audio(curve: dict, shots: list[dict], audio: dict, dest: Path, width: int = 1800) -> None:
    """Loudness over time with shot cuts, beat onsets and quiet gaps, for the agent to 'see' the sound."""
    db, step = curve["db"], curve["step_s"]
    total = len(db) * step
    h, top, bottom = 260, 30, 30
    img = Image.new("RGB", (width, h + top + bottom), (18, 18, 18))
    d = ImageDraw.Draw(img)
    font = _font(14)
    X = lambda t: int(t / total * (width - 1))
    Y = lambda v: top + int((1 - (min(0.0, max(-60.0, v)) + 60) / 60) * h)
    for g in audio.get("quiet_gaps", []):
        d.rectangle([X(g[0]), top, X(g[1]), top + h], fill=(40, 40, 70))
    cols = np.linspace(0, len(db), width + 1).astype(int)
    for x in range(width):
        seg = db[cols[x]:max(cols[x] + 1, cols[x + 1])]
        d.line([x, Y(float(seg.max())), x, top + h], fill=(70, 150, 220))
    for v in (-12, -24, -36, -48):
        d.line([0, Y(v), width, Y(v)], fill=(90, 90, 90))
        d.text((4, Y(v) - 16), f"{v} dB", fill=(220, 220, 220), font=font)
    for o in audio.get("onsets", []):
        d.line([X(o["t"]), top + h, X(o["t"]), top + h + 8], fill=(240, 200, 80))
    for s in shots:
        x = X(s["start_s"])
        d.line([x, top, x, top + h], fill=(240, 70, 70), width=2)  # 1 px lines vanish when the image is scaled down
        d.text((x + 3, 4), s["id"][1:].lstrip("0"), fill=(240, 150, 150), font=font)
    legend = "red line = cut (shot no. above)   yellow tick = onset   dark block = quiet"
    d.text((width - 8 - int(d.textlength(legend, font=font)), top + 4), legend, fill=(200, 200, 200), font=font)
    for t in range(0, int(total) + 1, 5 if total > 20 else 1):
        d.text((X(t) + 2, top + h + 10), f"{t}s", fill=(160, 160, 160), font=font)
    img.save(dest)


def frames_sheet(input_path: str | Path, start: int, end: int, dest: str | Path, step: int = 1,
                 width: int = 480, cols: int = 6, box: list[float] | None = None) -> Path:
    """Contact sheet of frames start..end (inclusive) with frame numbers, for precise localization."""
    info = probe(input_path)
    if start < 0 or end < start or step < 1:
        raise ValueError("need 0 <= start <= end and step >= 1")
    if info.frame_times and end >= len(info.frame_times) - 1:
        raise ValueError(f"requested f{end} beyond the final frame f{len(info.frame_times) - 2}")
    wanted = list(range(start, end + 1, step))
    if wanted[-1] != end:
        wanted.append(end)
    if len(wanted) > 120:
        raise ValueError("more than 120 frames; raise --step")
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        imgs = extract_frames(input_path, wanted, width, Path(tmp), box)
        font = _font(16)
        tiles = [_labelled(Image.open(imgs[f]).convert("RGB"), f"f{f}  {info.seconds_at(f):.2f}s", font) for f in wanted]
        _grid(tiles, cols=min(cols, len(tiles)), max_w=SHEET_SIDE).save(dest, quality=88)
    return dest


def parse_at(spec: str) -> tuple[int, list[float] | None, str]:
    """`F`, `F:x,y,w,h` or either with `=label`, e.g. `120:0.3,0.2,0.2,0.4=S003 Lin`."""
    spec, _, label = spec.partition("=")
    f, _, box = spec.partition(":")
    return int(f), ([float(v) for v in box.split(",")] if box else None), label.strip()


def compare_sheet(input_path: str | Path, items: list[tuple[int, list[float] | None, str]], dest: str | Path,
                  height: int = 480, cols: int = 4) -> Path:
    """Side-by-side crops from different frames, each scaled to the same height, so the same character,
    costume or prop in two shots is compared at one scale (the evidence continuity findings need)."""
    if len(items) < 2:
        raise ValueError("need at least two --at frames to compare")
    if len(items) > 24:
        raise ValueError("more than 24 crops; split the comparison")
    info = probe(input_path)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    width = min(1920, info.width)
    font = _font(16)
    tiles = []
    with tempfile.TemporaryDirectory() as tmp:
        imgs = extract_frames(input_path, [f for f, _, _ in items], width, Path(tmp))
        for f, box, label in items:
            im = Image.open(imgs[f]).convert("RGB")
            if box:
                _crop_expr(box)  # validates the box
                W, H = im.size
                x, y, w, h = box
                im = im.crop((int(x * W), int(y * H), max(int(x * W) + 2, int((x + w) * W)),
                              max(int(y * H) + 2, int((y + h) * H))))
            im = im.resize((max(1, round(im.width * height / im.height)), height), Image.LANCZOS)
            text = f"f{f}  {info.seconds_at(f):.2f}s" + (f"  {label}" if label else "")
            tiles.append(_labelled(im, text, font))
    _grid(tiles, cols=min(cols, len(tiles)), max_w=SHEET_SIDE).save(dest, quality=90)
    return dest


def _gray_frames(path: str | Path, a: int, b: int, w: int = 96) -> np.ndarray:
    info = probe(path)
    h = max(2, int(round(w * info.height / info.width / 2)) * 2)
    raw = _run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v:0", "-vf",
                f"select='between(n\\,{a}\\,{b})',scale={w}:{h}", "-fps_mode", "passthrough",
                "-pix_fmt", "gray", "-f", "rawvideo", "-"]).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, h, w).astype(np.float32)


def suggest_swaps(input_path: str | Path, covers: tuple[int, int], within: tuple[int, int],
                  avoid: list[tuple[int, int]] | None = None, top: int = 5) -> list[dict]:
    """Rank same-length source ranges inside `within` by how well they join the frames around `covers`.

    Cost is the mean pixel difference at both joins (frame before covers -> candidate start,
    candidate end -> frame after covers), on small grey frames. Lower joins more smoothly.
    """
    a, b = covers
    lo, hi = within
    length = b - a + 1
    if not lo <= a <= b <= hi:
        raise ValueError("covers must lie inside within")
    n = count_frames(input_path)
    if lo < 0 or hi >= n:
        raise ValueError(f"within {lo}-{hi} runs past the video (frames 0-{n - 1})")
    frames = _gray_frames(input_path, lo, hi)
    idx = lambda f: f - lo  # noqa: E731
    before = frames[idx(a - 1)] if a - 1 >= lo else None
    after = frames[idx(b + 1)] if b + 1 <= hi else None
    blocked = [(a, b)] + list(avoid or [])
    results = []
    for c in range(lo, hi - length + 2):
        d = c + length - 1
        if any(c <= y and x <= d for x, y in blocked):
            continue
        costs = []
        if before is not None:
            costs.append(float(np.abs(frames[idx(c)] - before).mean()))
        if after is not None:
            costs.append(float(np.abs(frames[idx(d)] - after).mean()))
        results.append({"src": [c, d], "join_cost": round(sum(costs) / len(costs), 2) if costs else 0.0,
                        "joins": [round(x, 2) for x in costs]})
    results.sort(key=lambda r: r["join_cost"])
    picked: list[dict] = []
    for r in results:  # keep candidates that are not near-duplicates of a better one
        if all(abs(r["src"][0] - p["src"][0]) > length // 4 for p in picked):
            picked.append(r)
        if len(picked) == top:
            break
    return picked


# ---------------------------------------------------------------- edits

def _resolve(base: Path, p: str) -> Path:
    path = Path(p)
    return path if path.is_absolute() else base / path


def _range(v, n: int, what: str) -> tuple[int, int]:
    if not (isinstance(v, list) and len(v) == 2 and all(isinstance(x, int) for x in v)):
        raise ValueError(f"{what} must be [first_frame, last_frame]")
    a, b = v
    if not 0 <= a <= b < n:
        raise ValueError(f"{what} {v} outside source frames 0..{n - 1}")
    return a, b


def load_edits(path: str | Path) -> tuple[dict, Path]:
    path = Path(path)
    edits = json.loads(path.read_text(encoding="utf-8"))
    if edits.get("schema") != EDITS_SCHEMA:
        raise ValueError(f"edits schema must be {EDITS_SCHEMA}")
    for key in ("source", "output", "segments"):
        if key not in edits:
            raise ValueError(f"edits missing '{key}'")
    if not edits["segments"]:
        raise ValueError("edits has no segments")
    return edits, path.resolve().parent


def plan(edits: dict, base: Path) -> dict:
    """Validate edits and compute the output frame map. Pure; no media is written."""
    src = _resolve(base, edits["source"])
    info = probe(src)
    _require_cfr(info, src)
    n = count_frames(src)
    segs, cursor = [], 0
    for i, s in enumerate(edits["segments"]):
        tag = f"segment {i}"
        if ("src" in s) == ("file" in s):
            raise ValueError(f"{tag}: give exactly one of 'src' or 'file'")
        item = {"index": i, "note": s.get("note", "")}
        if "src" in s:
            a, b = _range(s["src"], n, f"{tag} src")
            item.update(kind="src", src=[a, b], frames=b - a + 1)
            anchor = a
        else:
            frames = s.get("frames")
            if not isinstance(frames, int) or frames < 1:
                raise ValueError(f"{tag}: file segment needs integer 'frames' >= 1")
            path = _resolve(base, s["file"])
            if not path.exists():
                raise ValueError(f"{tag}: file not found: {path}")
            have = count_frames(path)
            if have < frames:
                raise ValueError(f"{tag}: {path.name} has {have} frames but 'frames' is {frames}; "
                                 f"re-export at least {frames} frames, or set frames to {have} and shorten covers")
            fi = probe(path)
            _require_cfr(fi, path)
            if abs(fi.width / fi.height - info.width / info.height) > 0.01 * info.width / info.height:
                raise ValueError(f"{tag}: {path.name} is {fi.width}x{fi.height} but the video is {info.width}x{info.height}; "
                                 "render would stretch it. Crop or pad it to the same shape first, e.g. "
                                 f"ffmpeg -i {path.name} -vf 'scale={info.width}:{info.height}:force_original_aspect_ratio="
                                 f"increase,crop={info.width}:{info.height}' -c:v ffv1 fixed.mkv")
            item.update(kind="file", file=str(path), frames=frames)
            anchor = None
        if "covers" in s:
            a, b = _range(s["covers"], n, f"{tag} covers")
            item["covers"] = [a, b]
            anchor = a
        boxes = s.get("protect", [])
        if boxes:
            if "covers" not in item:
                raise ValueError(f"{tag}: 'protect' needs 'covers' (the original frames whose captions to paste back)")
            have = item["covers"][1] - item["covers"][0] + 1
            if have != item["frames"]:
                c0 = item["covers"][0]
                raise ValueError(f"{tag}: covers has {have} frames but the segment has {item['frames']}; "
                                 f"use covers [{c0}, {c0 + item['frames'] - 1}] or change the segment length")
            item["protect"] = [_protect_spec(b, tag) for b in boxes]
        if "mask" in s:
            spec = s["mask"] if isinstance(s["mask"], dict) else {"file": s["mask"]}
            if "covers" not in item:
                raise ValueError(f"{tag}: 'mask' needs 'covers' (the original frames to keep outside the mask)")
            have = item["covers"][1] - item["covers"][0] + 1
            if have != item["frames"]:
                c0 = item["covers"][0]
                raise ValueError(f"{tag}: covers has {have} frames but the segment has {item['frames']}; "
                                 f"a masked repair keeps the length: use covers [{c0}, {c0 + item['frames'] - 1}]")
            mpath = _resolve(base, spec["file"])
            if not mpath.exists():
                raise ValueError(f"{tag}: mask not found: {mpath}")
            _require_cfr(probe(mpath), mpath)
            mframes = count_frames(mpath)
            if mframes < item["frames"]:
                raise ValueError(f"{tag}: mask {mpath.name} has {mframes} frames, the segment needs {item['frames']}")
            if info.pix_fmt not in ("yuv420p", "yuvj420p"):
                raise ValueError(f"{tag}: masked repair supports yuv420p sources only (this one is {info.pix_fmt})")
            item["mask"] = str(mpath)
        if boxes and info.pix_fmt not in ("yuv420p", "yuvj420p"):
            raise ValueError(f"{tag}: protect supports yuv420p sources only (this one is {info.pix_fmt}); "
                             "convert the video to 8-bit yuv420p first")
        # A segment is "changed" when its pixels differ from a plain copy of source frames.
        item["changed"] = item["kind"] == "file" or bool(boxes) or "mask" in item
        if "audio_from" in s:
            anchor = s["audio_from"]
            if anchor is not None:
                _range([anchor, anchor], n, f"{tag} audio_from")
        item["audio_from"] = anchor
        item["out"] = [cursor, cursor + item["frames"] - 1]
        cursor += item["frames"]
        segs.append(item)
    present = np.zeros(n, bool)
    for s in segs:
        for key in ("src", "covers"):
            if key in s:
                present[s[key][0]:s[key][1] + 1] = True
    dropped, start = [], None
    for i, p in enumerate(np.append(present, True)):
        if not p and start is None:
            start = i
        elif p and start is not None:
            dropped.append([start, i - 1])
            start = None
    audio = edits.get("audio", "follow")
    if isinstance(audio, dict):
        if "file" not in audio:
            raise ValueError("audio object must be {\"file\": path}")
        audio = {"file": str(_resolve(base, audio["file"]))}
    elif audio not in ("original", "follow", "none"):
        raise ValueError("audio must be 'original', 'follow', 'none' or {\"file\": path}")
    if audio == "original" and cursor != n:
        raise ValueError(f"audio 'original' needs the same frame count ({cursor} != {n}); use 'follow'")
    dropped_lines = []
    if edits.get("transcript"):
        fps_f = float(info.fps)
        lines = json.loads(_resolve(base, edits["transcript"]).read_text(encoding="utf-8"))["segments"]
        pcm = _read_pcm(src, 8000, 1).astype(np.float32) if info.has_audio else None
        ref = float(np.percentile(np.abs(pcm), 99)) if pcm is not None and len(pcm) else 0.0
        for a, b in dropped:
            t0, t1 = a / fps_f, (b + 1) / fps_f
            # word times from ASR are off by a frame or two: a cut in true silence removes no speech
            silent = False
            if pcm is not None and ref > 0:
                seg = pcm[int(t0 * 8000):int(t1 * 8000)]
                silent = len(seg) > 0 and float(np.sqrt(np.mean(seg ** 2))) < ref * 0.01
            for line in lines:
                words = line.get("words") or [{"w": line["text"], "start_s": line["start_s"], "end_s": line["end_s"]}]
                hit = [w for w in words if w["start_s"] < t1 and w["end_s"] > t0]
                if hit:
                    whole = all(t0 <= w["start_s"] and w["end_s"] <= t1 for w in words)
                    dropped_lines.append({"dropped": [a, b], "line": line["text"], "words": "".join(w["w"] for w in hit),
                                          "whole_line": whole, "silent": silent})
                elif line["start_s"] < t0 and line["end_s"] > t1 and not silent:
                    dropped_lines.append({"dropped": [a, b], "line": line["text"], "words": "",
                                          "whole_line": False, "between_words": True, "silent": False})
    return {"source": src, "info": info, "source_frames": n, "segments": segs, "output_frames": cursor,
            "dropped": dropped, "dropped_lines": dropped_lines, "audio": audio if info.has_audio or isinstance(audio, dict) else "none",
            "output": _resolve(base, edits["output"]),
            "delivery": _resolve(base, edits["delivery"]) if edits.get("delivery") else None}


# ---------------------------------------------------------------- render

def _split_source(p: dict, work: Path) -> list[int]:
    n = p["source_frames"]
    cuts = set()
    for s in p["segments"]:
        for key in ("src", "covers"):
            if key in s:
                cuts.update((s[key][0], s[key][1] + 1))
    cuts = sorted(c for c in cuts if 0 < c < n)
    # Re-time every frame by its index: sources that start at 0.021 s or run at 29.9995 fps
    # otherwise get a frame duplicated or shifted at the split points (seen on a real AI clip).
    fr = _fps_str(p["info"].fps)
    rng, _ = _color_props(p["source"], p["info"].height)
    vf = f"settb=1/({fr}),setpts=N"
    if _store(p["info"].pix_fmt) != p["info"].pix_fmt:
        vf += f",scale=in_range={rng}:out_range={rng},format={_store(p['info'].pix_fmt)}"
    _run(["ffmpeg", "-v", "error", "-y", "-i", str(p["source"]), "-map", "0:v:0",
          "-vf", vf, "-fps_mode", "passthrough", *FFV1, "-color_range", rng, "-f", "segment",
          "-segment_frames", ",".join(map(str, cuts or [n])), "-reset_timestamps", "1", str(work / "p%05d.mkv")])
    bounds = [0] + cuts + [n]
    if len(list(work.glob("p*.mkv"))) != len(bounds) - 1:
        raise MediaError("source split produced an unexpected number of pieces")
    return bounds


def _pieces(bounds: list[int], a: int, b: int, work: Path) -> list[Path]:
    i0, i1 = bounds.index(a), bounds.index(b + 1)
    return [work / f"p{i:05d}.mkv" for i in range(i0, i1)]


def _concat_list(files: list[Path], dest: Path) -> Path:
    dest.write_text("".join(f"file '{f.resolve()}'\n" for f in files), encoding="utf-8")
    return dest


def _protect_spec(entry, tag: str) -> dict:
    """[x, y, w, h] pastes the whole rectangle back; {"box": [...], "mode": "text"} pastes only the
    bright text strokes plus a grown outline, so a changed background behind the text stays changed."""
    spec = {"box": entry, "mode": "box"} if isinstance(entry, list) else dict(entry)
    box = spec.get("box")
    if not (isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in box)
            and box[2] > 0 and box[3] > 0 and box[0] + box[2] <= 1.0001 and box[1] + box[3] <= 1.0001):
        raise ValueError(f"{tag}: protect box must be [x, y, w, h] as fractions of the frame")
    if spec.get("mode", "box") not in ("box", "text"):
        raise ValueError(f"{tag}: protect mode must be 'box' or 'text'")
    spec.setdefault("mode", "box")
    if spec["mode"] == "text":
        spec["threshold"] = int(spec.get("threshold", 170))
        spec["grow"] = int(spec.get("grow", 4))
    return spec


def _box_px(box: list[float], w: int, h: int) -> tuple[int, int, int, int]:
    x, y = int(box[0] * w) // 2 * 2, int(box[1] * h) // 2 * 2
    bw = max(2, min(w - x, int(round(box[2] * w)) // 2 * 2))
    bh = max(2, min(h - y, int(round(box[3] * h)) // 2 * 2))
    return x, y, bw, bh


_SWS_MATRIX = {"bt709": "bt709", "smpte170m": "bt601", "bt470bg": "bt601", "fcc": "fcc", "smpte240m": "smpte240m",
               "bt2020nc": "bt2020", "bt2020c": "bt2020"}


def _color_props(path: Path, height: int) -> tuple[str, str]:
    """(range, colour space) of a file's video. Unlabelled gets what players assume: limited range,
    bt709 from 720p up, else bt601. yuvj formats are full range whatever the label says."""
    out = _run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                "stream=color_range,color_space,pix_fmt", "-of", "json", str(path)]).stdout
    st = (json.loads(out).get("streams") or [{}])[0]
    rng = st.get("color_range") if st.get("color_range") in ("tv", "pc") else "tv"
    if str(st.get("pix_fmt", "")).startswith("yuvj"):
        rng = "pc"
    space = st.get("color_space")
    if not space or space in ("unknown", "reserved") or space not in _SWS_MATRIX:
        space = "bt709" if height >= 720 else "smpte170m"
    return rng, space


def _convert_clip(s: dict, k: int, p: dict, bounds: list[int], work: Path) -> Path:
    info: VideoInfo = p["info"]
    fr = _fps_str(info.fps)
    out = work / f"c{k:04d}.mkv"
    # Every filter input gets the source's colour labels: overlay and scale convert between inputs whose
    # labels differ, so an unlabelled source next to a bt709-labelled clip would have its pasted-back
    # pixels shifted. Relabelling changes no pixels.
    rng, space = _color_props(p["source"], info.height)
    tags = f"setparams=range={rng}:colorspace={space}"
    # Every pixel-format change keeps the source's range: a full-range source would otherwise be squeezed
    # to limited range on the way into overlay's alpha formats (seen: verify failing outside the mask).
    keep = f"in_range={rng}:out_range={rng}"

    def fmt(f: str) -> str:
        return f"scale={keep},format={f}"
    if s["kind"] == "src":  # source frames with protected regions pasted back from the covered frames
        listing = _concat_list(_pieces(bounds, s["src"][0], s["src"][1], work), work / f"src{k:04d}.txt")
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing)]
        scaled = (f"[0:v]settb=1/({fr}),setpts=N,{tags},scale={info.width}:{info.height}:flags=lanczos:{keep},"
                  f"format={_store(info.pix_fmt)}")
    else:  # a repair clip: convert its pixels from its own range and matrix into the source's, then label
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", s["file"]]
        f_rng, f_space = _color_props(Path(s["file"]), probe(s["file"]).height)  # its own height decides its default
        scaled = (f"[0:v]settb=1/({fr}),setpts=N,setparams=range={f_rng}:colorspace={f_space},"
                  f"scale={info.width}:{info.height}:flags=lanczos:in_range={f_rng}:out_range={rng}"
                  f":in_color_matrix={_SWS_MATRIX[f_space]}:out_color_matrix={_SWS_MATRIX[space]},"
                  f"format={_store(info.pix_fmt)},{tags}")
    boxes = s.get("protect", [])
    graph = []
    if boxes or "mask" in s:
        a, b = s["covers"]
        cmd += ["-f", "concat", "-safe", "0", "-i", str(_concat_list(_pieces(bounds, a, b, work), work / f"cov{k:04d}.txt"))]
        labels = "".join(f"[o{j}]" for j in range(len(boxes)))
        orig = "[orig]" if "mask" in s else ""
        graph.append(f"[1:v]settb=1/({fr}),setpts=N,{tags},split={len(boxes) + bool(orig)}{orig}{labels}")
    if "mask" in s:  # the repair shows only inside the mask; everything outside stays the original
        cmd += ["-i", s["mask"]]
        graph.append(f"{scaled}[rep]")
        graph.append(f"[2:v]settb=1/({fr}),setpts=N,scale={info.width}:{info.height},format=gray[mk]")
        graph.append(f"[rep]{fmt('yuva420p')}[ra];[ra][mk]alphamerge[rm]")
        graph.append(f"[orig]{fmt('yuv420p')}[om];[om][rm]overlay=0:0:eof_action=pass:format=yuv420,{fmt(_store(info.pix_fmt))}[b0]")
    else:
        graph.append(f"{scaled}[b0]")
    for j, spec in enumerate(boxes):
        x, y, bw, bh = _box_px(spec["box"], info.width, info.height)
        if spec["mode"] == "box":
            graph.append(f"[o{j}]crop={bw}:{bh}:{x}:{y}[c{j}]")
        else:  # key bright strokes, grow to cover the dark outline, paste only those pixels
            grow = ",".join(["dilation"] * max(1, spec["grow"]))
            graph.append(f"[o{j}]crop={bw}:{bh}:{x}:{y},split[cc{j}][cm{j}]")
            graph.append(f"[cm{j}]format=gray,lut=c0='if(gt(val,{spec['threshold']}),255,0)',{grow}[m{j}]")
            graph.append(f"[cc{j}]{fmt('yuva420p')}[ca{j}];[ca{j}][m{j}]alphamerge[c{j}]")
        graph.append(f"[b{j}]{fmt('yuv420p')}[bm{j}];[bm{j}][c{j}]overlay={x}:{y}:eof_action=pass:format=yuv420[b{j + 1}]")
    last = len(boxes)
    graph.append(f"[b{last}]{fmt(_store(info.pix_fmt))}[vout]")
    # Constant-rate output gives every packet a duration, like the source pieces; without it the
    # concat demuxer can misplace the next piece at rates like 30 fps and drop a frame.
    cmd += ["-filter_complex", ";".join(graph), "-map", "[vout]", "-frames:v", str(s["frames"]),
            "-r", fr, "-fps_mode", "cfr", "-an", *FFV1, "-color_range", rng, str(out)]
    _run(cmd)
    got = count_packets(out)
    if got != s["frames"]:
        raise ValueError(f"segment {s['index']}: {s.get('file', 'source')} gave {got} frames, "
                         f"edits declare {s['frames']}")
    return out


def _read_pcm(path: Path, sr: int, ch: int) -> np.ndarray:
    raw = _run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", str(ch), "-ar", str(sr),
                "-f", "s16le", "-"]).stdout
    return np.frombuffer(raw, np.int16).reshape(-1, ch)


def _sample(frame: int, sr: int, fps: Fraction) -> int:
    return int(round(frame * sr / fps))


def _joint_segments(p: dict) -> list[int]:
    """Indices of segments where audio does not continue from the previous one (fade + joint)."""
    joints, prev_end = [], None
    for k, s in enumerate(p["segments"]):
        anchor = s["audio_from"]
        if k and not (anchor is not None and prev_end is not None and anchor == prev_end):
            joints.append(k)
        prev_end = anchor + s["frames"] if anchor is not None else None
    return joints


def follow_audio(p: dict, pcm: np.ndarray, sr: int) -> tuple[np.ndarray, list[float]]:
    """Each segment takes source audio from its anchor; short fades only where audio jumps."""
    fps = p["info"].fps
    parts, joints = [], []
    jump = set(_joint_segments(p))
    fade = int(sr * FADE_MS / 1000)
    total = _sample(p["output_frames"], sr, fps)
    for k, s in enumerate(p["segments"]):
        length = _sample(s["out"][1] + 1, sr, fps) - _sample(s["out"][0], sr, fps)
        chunk = np.zeros((length, pcm.shape[1]), np.float32)
        anchor = s["audio_from"]
        if anchor is not None:
            a = _sample(anchor, sr, fps)
            got = pcm[a:a + length].astype(np.float32)
            chunk[:len(got)] = got
        if k in jump:
            joints.append(_sec(s["out"][0], fps))
            ramp = np.linspace(1.0, 0.0, min(fade, len(parts[-1])))[:, None]
            parts[-1][-len(ramp):] *= ramp
            ramp_in = np.linspace(0.0, 1.0, min(fade, len(chunk)))[:, None]
            chunk[:len(ramp_in)] *= ramp_in
        parts.append(chunk)
    out = np.concatenate(parts)[:total] if parts else np.zeros((0, pcm.shape[1]), np.float32)
    return np.clip(np.round(out), -32768, 32767).astype(np.int16), joints


def check(edits_path: str | Path) -> dict:
    """Dry run: validate edits and report what render would do, without writing media."""
    edits, base = load_edits(edits_path)
    p = plan(edits, base)
    info: VideoInfo = p["info"]
    fps = info.fps
    warnings = []
    if p["output"].suffix.lower() != ".mkv":
        warnings.append("output must be a .mkv lossless master")
    joints = len(_joint_segments(p)) if p["audio"] == "follow" else 0
    if p["dropped_lines"]:
        for d in p["dropped_lines"]:
            if d.get("silent"):
                continue  # the dropped audio is silence; the word times were just approximate
            if d.get("between_words"):
                warnings.append(f"cut {d['dropped'][0]}-{d['dropped'][1]} falls inside a line, between words: "
                                f"{d['line']!r} (the line or song will skip)")
            elif not d["whole_line"]:
                warnings.append(f"cut {d['dropped'][0]}-{d['dropped'][1]} removes part of a line: {d['line']!r}")
    elif p["dropped"] and not edits.get("transcript"):
        warnings.append("frames are dropped but no transcript is given: check by ear that no line is cut")
    pixels = info.width * info.height * p["output_frames"]
    est_gb = round(pixels * 0.26 / 1e9, 2)  # FFV1 measured about 0.26 bytes per pixel on AI footage
    return {
        "output_frames": p["output_frames"], "output_s": _sec(p["output_frames"], fps),
        "duration_change_s": round(_sec(p["output_frames"], fps) - _sec(p["source_frames"], fps), 3),
        "segments": [{"index": s["index"], "kind": s["kind"], "out": s["out"], "frames": s["frames"],
                      **({"src": s["src"]} if "src" in s else {"file": Path(s["file"]).name}),
                      **({"covers": s["covers"]} if "covers" in s else {}),
                      "protect": len(s.get("protect", [])), **({"mask": Path(s["mask"]).name} if "mask" in s else {}),
                      "note": s["note"]} for s in p["segments"]],
        "dropped_source_frames": p["dropped"],
        "dropped_s": [[_sec(a, fps), _sec(b + 1, fps)] for a, b in p["dropped"]],
        "dropped_lines": p["dropped_lines"],
        "audio": p["audio"] if isinstance(p["audio"], str) else "file",
        "audio_joints": joints,
        "estimated_master_gb": est_gb,
        "estimated_peak_disk_gb": round(est_gb * 2.2, 2),
        "warnings": warnings,
    }


def _timing_check(path: Path, frames: int, fps: Fraction, *, delivery: bool) -> dict:
    """FFV1 is intra-only. Decode the delivery in presentation order (B frames, edit lists)."""
    kind = "frame" if delivery else "packet"
    check = {"check": "delivery_timing" if delivery else "master_timing", "passed": False,
             "frames": frames, "fps": _fps_str(fps)}
    if not path.is_file():
        return {**check, "detail": f"missing file: {path}"}
    try:
        data = json.loads(_run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                f"{kind}=pts:stream=time_base", "-of", "json", str(path)]).stdout)
        tick = Fraction(data["streams"][0]["time_base"])
        period = 1 / (fps * tick)
        rows = data.get(kind + "s", [])
        check["observed"] = len(rows)
        if len(rows) != frames:
            return {**check, "detail": f"expected {frames} frames, got {len(rows)}"}
        previous = -1
        for i, entry in enumerate(rows):
            pts = entry.get("pts")
            # Half a container tick allows rounding in millisecond MKV without accumulating drift.
            if pts is None or pts <= previous or 2 * abs(pts * period.denominator - i * period.numerator) > period.denominator:
                return {**check, "detail": f"invalid presentation timestamp at frame {i}: {pts}",
                        "first_mismatch_out_frame": i}
            previous = pts
    except (MediaError, IndexError, ValueError, KeyError, ZeroDivisionError) as exc:
        return {**check, "detail": f"cannot inspect presentation timestamps: {exc}"}
    return {**check, "passed": True}


def _encode_delivery(master: Path, target: Path, p: dict) -> None:
    info = p["info"]
    rate = _fps_str(info.fps)
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(master)]
    video = ["-map", "0:v:0", "-vf", f"settb=1/({rate}),setpts=N", "-r", rate, "-fps_mode", "cfr",
             "-c:v", "libx264", "-crf", "16", "-preset", "medium", "-pix_fmt", "yuv420p"]
    end = ["-movflags", "+faststart", str(target)]
    # Preserve the original AAC in MP4 where the container can retain its encoder delay.
    if p["audio"] == "original" and info.audio_codec == "aac" and target.suffix.lower() == ".mp4":
        try:
            _run(cmd + ["-i", str(p["source"])] + video + ["-map", "1:a:0", "-c:a", "copy"] + end)
            sr, ch = info.sample_rate, info.channels
            if np.array_equal(_read_pcm(target, sr, ch), _read_pcm(master, sr, ch)):
                return
        except MediaError:
            pass  # Fall back to encoding from the master, as for incompatible source audio.
    _run(cmd + video + ["-map", "0:a?", "-c:a", "aac", "-b:a", "192k"] + end)


def render(edits_path: str | Path, keep_work: bool = False) -> dict:
    edits, base = load_edits(edits_path)
    p = plan(edits, base)
    info: VideoInfo = p["info"]
    master: Path = p["output"]
    if master.suffix.lower() != ".mkv":
        raise ValueError("output must be a .mkv lossless master")
    master.parent.mkdir(parents=True, exist_ok=True)
    work = master.parent / f".{master.stem}.work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    joints: list[float] = []
    try:
        bounds = _split_source(p, work)
        order: list[Path] = []
        for k, s in enumerate(p["segments"]):
            if not s["changed"]:
                order += _pieces(bounds, s["src"][0], s["src"][1], work)
            else:
                order.append(_convert_clip(s, k, p, bounds, work))
        audio = p["audio"]
        # One pass: concatenate the lossless pieces and mux audio, so the video is copied only once.
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i",
               str(_concat_list(order, work / "list.txt"))]
        if audio in ("original", "follow"):
            # Decoded PCM, not a stream copy: copying AAC into MKV can drop its encoder-delay edit list.
            sr, ch = int(info.sample_rate), int(info.channels)
            pcm = _read_pcm(p["source"], sr, ch)
            if audio == "follow":
                pcm, joints = follow_audio(p, pcm, sr)
            raw = work / "audio.pcm"
            raw.write_bytes(pcm.tobytes())
            cmd += ["-f", "s16le", "-ar", str(sr), "-ac", str(ch), "-i", str(raw), "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-c:a", "pcm_s16le"]
        elif isinstance(audio, dict):
            # cut the track to the picture, so master and delivery end with the last frame (verify expects this)
            cmd += ["-i", audio["file"], "-map", "0:v", "-map", "1:a:0", "-c:v", "copy", "-c:a", "pcm_s24le",
                    "-t", f"{float(p['output_frames'] / info.fps):.6f}"]
        else:
            cmd += ["-map", "0:v", "-c", "copy"]
        # Build into the work folder and move into place only once checked: a failed render must not leave a
        # broken file under the name an earlier, verified master had.
        new_master = work / f"new{master.suffix}"
        # The final packet of a split MKV can have no duration. Concat then starts the next
        # piece on that same PTS. Re-clock the intra-only video by global packet number,
        # retaining stream copy and rounding each timestamp independently at fractional rates.
        step = f"{info.fps.denominator}/({info.fps.numerator}*TB)"
        clock = f"setts=ts=round(N*{step}):duration=round((N+1)*{step})-round(N*{step})"
        _run(cmd + ["-bsf:v", clock, str(new_master)])
        got = count_packets(new_master)
        if got != p["output_frames"]:
            raise MediaError(f"master has {got} frames, edits imply {p['output_frames']}; not delivering")
        timing = _timing_check(new_master, got, info.fps, delivery=False)
        if not timing["passed"]:
            raise MediaError(f"master: {timing['detail']}; not delivering")
        delivery = p["delivery"]
        new_delivery = work / f"new_delivery{delivery.suffix}" if delivery else None
        if delivery:
            _encode_delivery(new_master, new_delivery, p)
            timing = _timing_check(new_delivery, got, info.fps, delivery=True)
            if not timing["passed"]:
                raise MediaError(f"delivery: {timing['detail']}; not delivering")
        if delivery:  # delivery first: if moving it fails, the old master and its records still match
            delivery.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(new_delivery), str(delivery))
        os.replace(new_master, master)
    finally:
        if not keep_work:
            shutil.rmtree(work, ignore_errors=True)
    fps = info.fps
    record = {
        "schema": RENDER_SCHEMA,
        "source": {"path": str(p["source"]), "sha256": sha256_file(p["source"]), "frames": p["source_frames"],
                   "seconds": _sec(p["source_frames"], fps)},
        "master": {"path": str(master), "sha256": sha256_file(master), "frames": p["output_frames"],
                   "seconds": _sec(p["output_frames"], fps)},
        "delivery": str(p["delivery"]) if p["delivery"] else None,
        "duration_change_s": round(_sec(p["output_frames"], fps) - _sec(p["source_frames"], fps), 3),
        "audio": p["audio"],
        "audio_joints_s": joints,
        "dropped_source_frames": p["dropped"],
        "dropped_lines": p["dropped_lines"],
        "segments": [{k: v for k, v in s.items() if k != "index"} for s in p["segments"]],
    }
    master.with_suffix(".render.json").write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    return record


# ---------------------------------------------------------------- verify

def _decode_pass(path: Path, crops: list[tuple[int, int, tuple[int, int, int, int], str]]) -> tuple[list[str], list]:
    """One decode of `path`: md5 of every frame, plus each crop (frames a..b, pixel box) as md5s
    ("box") or a grey array ("text"). Decoding a 4K file once instead of once per check is most
    of verify's cost."""
    with tempfile.TemporaryDirectory(prefix="fixslop-verify-") as tmp:
        t = Path(tmp)
        labels = "".join(f"[c{i}]" for i in range(len(crops)))
        graph = [f"[0:v]split={len(crops) + 1}[full]{labels}" if crops else "[0:v]null[full]"]
        outs = ["-map", "[full]", "-fps_mode", "passthrough", "-f", "framemd5", str(t / "full.md5")]
        for i, (a, b, (x, y, w, h), mode) in enumerate(crops):
            fmt = ",format=gray" if mode == "text" else ""
            graph.append(f"[c{i}]select='between(n\\,{a}\\,{b})',crop={w}:{h}:{x}:{y}{fmt}[o{i}]")
            if mode == "text":
                outs += ["-map", f"[o{i}]", "-fps_mode", "passthrough", "-f", "rawvideo", str(t / f"c{i}.raw")]
            else:
                outs += ["-map", f"[o{i}]", "-fps_mode", "passthrough", "-f", "framemd5", str(t / f"c{i}.md5")]
        _run(["ffmpeg", "-v", "error", "-y", "-i", str(path), "-filter_complex", ";".join(graph), *outs])

        results = []
        for i, (a, b, (x, y, w, h), mode) in enumerate(crops):
            if mode == "text":
                results.append(np.fromfile(t / f"c{i}.raw", np.uint8).reshape(-1, h, w))
            else:
                results.append(_frame_digests(t / f"c{i}.md5"))
        return _frame_digests(t / "full.md5"), results


def _raw_frames(path: Path, a: int, count: int, w: int, h: int, fmt: str):
    """Stream frames a..a+count-1 of `path` as raw numpy frames, one at a time."""
    import subprocess
    size = w * h + 2 * ((w + 1) // 2) * ((h + 1) // 2) if fmt == "yuv420p" else w * h  # chroma rounds up
    proc = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(path), "-vf",
                             f"select='between(n\\,{a}\\,{a + count - 1})',scale={w}:{h},format={fmt}",
                             "-fps_mode", "passthrough", "-f", "rawvideo", "-"], stdout=subprocess.PIPE)
    try:
        for _ in range(count):
            buf = proc.stdout.read(size)
            if len(buf) < size:
                return
            yield np.frombuffer(buf, np.uint8)
    finally:
        proc.stdout.close()
        proc.wait()


def masked_outside_same(source: Path, master: Path, mask: Path, covers0: int, out0: int, count: int,
                        w: int, h: int) -> int:
    """Frames where every pixel outside the mask (luma, and chroma outside the 2x2-grown mask) is
    identical to the original. Returns the number of such frames."""
    same = 0
    ysz = w * h
    for src_f, out_f, m in zip(_raw_frames(source, covers0, count, w, h, "yuv420p"),
                               _raw_frames(master, out0, count, w, h, "yuv420p"),
                               _raw_frames(mask, 0, count, w, h, "gray")):
        outside = m.reshape(h, w) == 0
        cw, ch = (w + 1) // 2, (h + 1) // 2  # odd sizes: the last chroma column/row covers one pixel
        padded = np.pad(outside, ((0, ch * 2 - h), (0, cw * 2 - w)), mode="edge")
        c_out = padded.reshape(ch, 2, cw, 2).all(axis=(1, 3))
        ok = np.array_equal(src_f[:ysz].reshape(h, w)[outside], out_f[:ysz].reshape(h, w)[outside])
        csz = cw * ch
        for off in (ysz, ysz + csz):
            sc = src_f[off:off + csz].reshape(ch, cw)
            oc = out_f[off:off + csz].reshape(ch, cw)
            ok = ok and np.array_equal(sc[c_out], oc[c_out])
        same += bool(ok)
    return same


def verify(edits_path: str | Path) -> dict:
    """Prove that kept frames, protected regions and kept audio are unchanged in the master."""
    edits, base = load_edits(edits_path)
    p = plan(edits, base)
    info: VideoInfo = p["info"]
    master: Path = p["output"]
    if not master.exists():
        raise ValueError(f"master not found: {master}; run render first")
    jobs = []  # (segment, spec, pixel box)
    for s in p["segments"]:
        for spec in s.get("protect", []):
            jobs.append((s, spec, _box_px(spec["box"], info.width, info.height)))
    src_crops = [(s["covers"][0], s["covers"][1], px, spec["mode"]) for s, spec, px in jobs]
    out_crops = [(s["out"][0], s["out"][1], px, spec["mode"]) for s, spec, px in jobs]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(2) as pool:
        fs = pool.submit(_decode_pass, p["source"], src_crops)
        fo = pool.submit(_decode_pass, master, out_crops)
        (src_md5, src_res), (out_md5, out_res) = fs.result(), fo.result()
    checks = [_timing_check(master, p["output_frames"], info.fps, delivery=False)]
    if p["delivery"]:
        checks.append(_timing_check(p["delivery"], p["output_frames"], info.fps, delivery=True))
    ok = all(c["passed"] for c in checks)
    if len(out_md5) != p["output_frames"]:
        ok = False
        checks.append({"check": "frame_count", "passed": False,
                       "detail": f"master has {len(out_md5)} frames, edits imply {p['output_frames']}"})
    kept_total = kept_same = moved = 0
    for s in p["segments"]:
        if not s["changed"] and "covers" in s and s["covers"] != s["src"]:
            moved += s["frames"]
        if not s["changed"]:
            a, b = s["src"]
            o = s["out"][0]
            want, got = src_md5[a:b + 1], out_md5[o:o + s["frames"]]
            same = sum(x == y for x, y in zip(want, got))
            kept_total += s["frames"]
            kept_same += same
            passed = same == s["frames"]
            ok &= passed
            entry = {"check": "kept_frames", "segment": s["index"], "src": s["src"], "out": s["out"],
                     "identical": same, "frames": s["frames"], "passed": passed}
            if not passed:
                first = next((i for i, (x, y) in enumerate(zip(want, got)) if x != y), len(got))
                entry["first_mismatch_out_frame"] = o + first
            checks.append(entry)
        for j, (js, spec, px) in enumerate(jobs):
            if js is not s:
                continue
            want, got = src_res[j], out_res[j]
            if spec["mode"] == "box":
                same = sum(x == y for x, y in zip(want, got)) if len(want) == len(got) else 0
            else:  # every bright text pixel of the original must be present unchanged
                same = 0
                if want.shape == got.shape:
                    core = want > spec["threshold"]
                    same = int(sum(np.array_equal(w[c], g[c]) for w, g, c in zip(want, got, core)))
            passed = same == s["frames"]
            ok &= passed
            checks.append({"check": "protected_region", "segment": s["index"], "box": spec["box"],
                           "mode": spec["mode"], "pixels": list(px), "identical": same, "frames": s["frames"],
                           "passed": passed})
    for s in p["segments"]:
        if "mask" not in s:
            continue
        same = masked_outside_same(p["source"], master, Path(s["mask"]), s["covers"][0], s["out"][0], s["frames"],
                                   info.width, info.height)
        passed = same == s["frames"]
        ok &= passed
        checks.append({"check": "outside_mask_unchanged", "segment": s["index"], "covers": s["covers"],
                       "out": s["out"], "identical": same, "frames": s["frames"], "passed": passed})
    audio = p["audio"]
    if audio == "original":
        sr, ch = int(info.sample_rate), int(info.channels)
        passed = bool(np.array_equal(_read_pcm(p["source"], sr, ch), _read_pcm(master, sr, ch)))
        ok &= passed
        checks.append({"check": "audio_identical", "passed": passed})
    elif audio == "follow":
        sr, ch = int(info.sample_rate), int(info.channels)
        src_pcm, out_pcm = _read_pcm(p["source"], sr, ch), _read_pcm(master, sr, ch)
        fade = int(sr * FADE_MS / 1000)
        expected, _ = follow_audio(p, src_pcm, sr)
        same_len = len(expected) == len(out_pcm)
        passed = same_len and bool(np.array_equal(expected, out_pcm))
        ok &= passed
        checks.append({"check": "audio_follows_edits", "passed": passed,
                       "detail": "every sample matches the source at its anchor, except declared fades"
                       if passed else f"expected {len(expected)} samples, got {len(out_pcm)} or content differs",
                       "fade_ms": FADE_MS if fade else 0})
    elif isinstance(audio, dict):  # the user's own track: the master must carry it unchanged and unshifted
        meta = json.loads(_run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                                "stream=sample_rate,channels", "-of", "json", audio["file"]]).stdout)["streams"][0]
        sr, ch = int(meta["sample_rate"]), int(meta["channels"])
        want, got = _read_pcm(Path(audio["file"]), sr, ch), _read_pcm(master, sr, ch)
        n_out = _sample(p["output_frames"], sr, info.fps)
        want = want[:n_out]
        m = min(len(want), len(got))
        diff = int(np.abs(want[:m].astype(np.int32) - got[:m].astype(np.int32)).max()) if m else 0
        passed = m > 0 and diff <= 1 and abs(len(got) - len(want)) <= sr // int(info.fps or 1)
        ok &= passed
        checks.append({"check": "audio_matches_file", "passed": passed, "file": audio["file"],
                       "detail": f"{m} samples compared, max difference {diff} (1 = rounding)"
                       + ("" if len(want) >= n_out else f"; the file is {(n_out - len(want)) / sr:.2f}s shorter than the video")})
    fps = info.fps
    result = {
        "schema": VERIFY_SCHEMA,
        "generator": watermark.GENERATOR,
        "passed": bool(ok),
        "master": str(master),
        "master_sha256": sha256_file(master),
        "source_frames": p["source_frames"],
        "output_frames": len(out_md5),
        "duration_change_s": round(_sec(len(out_md5), fps) - _sec(p["source_frames"], fps), 3),
        "kept_frames_identical": f"{kept_same}/{kept_total}",
        "changed_frames": sum(s["frames"] for s in p["segments"] if s["changed"]),
        "moved_frames": moved,
        "dropped_source_frames": p["dropped"],
        "checks": checks,
        "not_checked": ["whether the repair looks right: inspect the changed segments",
                        "whether cuts land on the beat or between lines: listen at audio joints"],
    }
    master.with_suffix(".verify.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result
