"""Cinematic rendering: voice-over, photo Ken Burns, news graphics, music, and the vertical Short.

Each scene is rendered frame-by-frame with Pillow and piped into ffmpeg, scenes run in
parallel, then the video is joined and muxed with a mixed soundtrack (voice + music bed
that ducks under the voice + transition whooshes), loudness-normalized for YouTube.
"""
import asyncio
import math
import os
import random
import re
import subprocess
import sys
import textwrap
import wave
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from functools import lru_cache
from pathlib import Path

import edge_tts
import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

import config

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
FPS = 30
SR = 48000
LEAD = 0.35            # seconds of picture before narration starts in each scene
TAIL = 0.55            # seconds after narration ends
ACCENT = (0, 214, 255)
HOT = (255, 59, 48)    # news red for tags / subscribe
WHITE = (255, 255, 255)
INK = (8, 10, 20)

# macOS fonts first; on Linux (the GitHub Actions runner) Liberation Sans is the Arial look-alike
_FONT_DIRS = ["/System/Library/Fonts/Supplemental", "/Library/Fonts", "/usr/share/fonts/truetype/liberation",
              "/usr/share/fonts/truetype/liberation2", "/usr/share/fonts/truetype/dejavu"]


@lru_cache(maxsize=64)
def font(size: int, bold: bool = True):
    names = ["Arial Black.ttf", "Arial Bold.ttf", "LiberationSans-Bold.ttf", "DejaVuSans-Bold.ttf"] if bold == "black" else (
        ["Arial Bold.ttf", "LiberationSans-Bold.ttf", "DejaVuSans-Bold.ttf"] if bold
        else ["Arial.ttf", "LiberationSans-Regular.ttf", "DejaVuSans.ttf"])
    for d in _FONT_DIRS:
        for n in names:
            if (Path(d) / n).exists():
                return ImageFont.truetype(str(Path(d) / n), size)
    return ImageFont.load_default(size)


def wrap_px(text: str, f, max_w: int, max_lines: int = 3) -> list[str]:
    lines, cur = [], ""
    for w in text.split():
        t = f"{cur} {w}".strip()
        if f.getlength(t) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(".,;:") + "…"
    return lines


def fit_font(text: str, bold, start: int, smallest: int, max_w: int, max_lines: int):
    """Largest font size at which `text` fits in max_lines lines of max_w pixels, so on-screen
    text is never cut off."""
    for size in range(start, smallest - 1, -2):
        f = font(size, bold)
        if len(wrap_px(text, f, max_w, 99)) <= max_lines:
            return f
    return font(smallest, bold)


def ease_out(x: float) -> float:
    x = min(max(x, 0.0), 1.0)
    return 1 - (1 - x) ** 3


def ease_io(x: float) -> float:
    """Slow start, slow finish: camera moves that feel like a real dolly, not a linear slide."""
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


# =====================================================================  VOICE

async def _tts(text: str, path: Path, rate: str):
    audio, words = bytearray(), []
    comm = edge_tts.Communicate(text, config.VOICE, rate=rate, boundary="WordBoundary")
    async for ch in comm.stream():
        if ch["type"] == "audio":
            audio += ch["data"]
        elif ch["type"] == "WordBoundary":
            words.append((ch["offset"] / 1e7, (ch["offset"] + ch["duration"]) / 1e7, ch["text"]))
    path.write_bytes(bytes(audio))
    return words


class VoiceUnavailable(RuntimeError):
    pass


def speak(text: str, path: Path, rate: str = config.VOICE_RATE):
    """Microsoft's free voice drops some requests from cloud servers (about 1 in 3 on GitHub), so
    retry with growing pauses before giving up."""
    import time
    err = None
    for attempt in range(8):
        try:
            words = asyncio.run(_tts(text, path, rate))
            if path.exists() and path.stat().st_size > 0:
                return words
        except Exception as e:
            err = e
        time.sleep(2 + 3 * attempt)
    raise VoiceUnavailable(f"Edge voice failed 8 times: {err!r}")


def _piper(text: str, path: Path):
    """Backup voice: Piper runs on this machine (no outside service). Needs `pip install piper-tts`
    and PIPER_VOICE=/path/to/voice.onnx. Piper gives no word timings, so spread the clip's length
    over the words by their length (good enough for captions)."""
    subprocess.run([sys.executable, "-m", "piper", "-m", os.environ["PIPER_VOICE"], "-f", str(path)],
                   input=text.encode(), capture_output=True, check=True)
    dur = len(decode(path)) / SR
    toks = text.split()
    weights = [len(w) + 2 for w in toks]
    total, t, words = sum(weights) or 1, 0.0, []
    for w, wt in zip(toks, weights):
        d = dur * wt / total
        words.append((t, t + d, w.strip(".,!?;:\"'")))
        t += d
    return words


def decode(path: Path) -> np.ndarray:
    raw = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).copy()


def voice_track(parts: list[str], out: Path, rate: str = config.VOICE_RATE, gap: float = 0.12):
    """Speak each beat separately and join them, so we know exactly when each beat starts.
    Returns (beat_start_times, words_with_absolute_times, duration). If Microsoft's voice keeps
    failing, the whole track is redone with the Piper backup voice so one video never mixes voices."""
    engines = ["edge"] + (["piper"] if os.environ.get("PIPER_VOICE") else [])
    for engine in engines:
        audio, starts, words, t = [], [], [], 0.0
        try:
            for k, text in enumerate(parts):
                clip = out.with_name(f"{out.stem}_{k}.{'mp3' if engine == 'edge' else 'wav'}")
                w = speak(text, clip, rate) if engine == "edge" else _piper(text, clip)
                a = decode(clip)
                starts.append(t)
                words += [(a0 + t, a1 + t, txt) for a0, a1, txt in w]
                audio += [a, np.zeros(int(gap * SR), np.float32)]
                t += len(a) / SR + gap
                clip.unlink()
            break
        except VoiceUnavailable as e:
            if engine == engines[-1]:
                raise
            print(f"  ! {e} - switching this track to the backup voice")
    track = np.concatenate(audio[:-1]) if audio else np.zeros(SR, np.float32)
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes((np.clip(track, -1, 1) * 32767).astype(np.int16).tobytes())
    return starts, words, len(track) / SR


# =====================================================================  PHOTOS

def _abstract_bg(seed: int, w=2400, h=1350) -> Image.Image:
    rnd = random.Random(seed)
    img = Image.new("RGB", (w, h), (8, 10, 28))
    d = ImageDraw.Draw(img)
    for _ in range(7):
        r = rnd.randint(200, 520)
        x, y = rnd.randint(0, w), rnd.randint(0, h)
        c = rnd.choice([(0, 120, 200), (90, 30, 170), (0, 170, 190), (160, 20, 90)])
        d.ellipse([x - r, y - r, x + r, y + r], fill=c)
    img = img.filter(ImageFilter.GaussianBlur(140))
    g = ImageDraw.Draw(img)
    for x in range(0, w, 60):
        g.line([(x, 0), (x, h)], fill=(255, 255, 255), width=1)
    return Image.blend(img.filter(ImageFilter.GaussianBlur(140)), img, 0.08)


def _name_card(name: str, w=2400, h=1350) -> Image.Image:
    """Used when no photo of the subject exists: the subject's name, big, so the screen still matches the voice."""
    img = _abstract_bg(sum(map(ord, name)), w, h)
    d = ImageDraw.Draw(img)
    f = fit_font(name.upper(), "black", 220, 110, w - 500, 2)
    lines = wrap_px(name.upper(), f, w - 500, 2)
    y = h // 2 - len(lines) * f.size * 0.6
    for l in lines:
        d.text((w // 2, y + f.size * 0.6), l, font=f, fill=WHITE, anchor="mm")
        y += f.size * 1.15
    d.rectangle([w // 2 - 160, y + 40, w // 2 + 160, y + 52], fill=ACCENT)
    return img


def _logo_card(path, w=2400, h=1350) -> Image.Image:
    """Company/product logo centered on a clean light card over a dark backdrop."""
    logo = Image.open(path).convert("RGBA")
    img = _abstract_bg(7, w, h)
    cw, ch = (int(w * 0.56), int(h * 0.5)) if w > h else (int(w * 0.84), int(h * 0.22))
    card = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    ImageDraw.Draw(card).rounded_rectangle([0, 0, cw, ch], 40, fill=(248, 249, 252, 255))
    logo.thumbnail((int(cw * 0.75), int(ch * 0.6)), Image.LANCZOS)
    card.alpha_composite(logo, ((cw - logo.width) // 2, (ch - logo.height) // 2))
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle([(w - cw) // 2 + 10, (h - ch) // 2 + 24, (w + cw) // 2 + 10, (h + ch) // 2 + 24], 40, fill=(0, 0, 0, 150))
    img = img.convert("RGBA")
    y = (h - ch) // 2 if w > h else int(h * 0.40) - ch // 2  # vertical: keep clear of the captions
    shadow = shadow.transform(shadow.size, Image.AFFINE, (1, 0, 0, 0, 1, (h - ch) // 2 - y))
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(30)))
    img.alpha_composite(card, ((w - cw) // 2, y))
    return img.convert("RGB")


def _framed(img: Image.Image, w=2400, h=1350) -> Image.Image:
    """Portrait or small photo: show all of it, over a blurred, darkened copy of itself (news style)."""
    bg = cover(img, w // 4, h // 4).crop((0, 0, w // 4, h // 4)).filter(ImageFilter.GaussianBlur(10)).resize((w, h))
    bg = Image.blend(bg, Image.new("RGB", (w, h)), 0.45)
    fg = img.copy()
    fg.thumbnail((int(w * 0.9), int(h * 0.92)), Image.LANCZOS)
    if fg.height < h * 0.92:  # upscale small images to fill the height
        s = h * 0.92 / fg.height
        fg = img.resize((int(img.width * s), int(img.height * s)), Image.LANCZOS)
    bg.paste(fg, ((w - fg.width) // 2, (h - fg.height) // 2))
    return bg


def _teal_orange(img: Image.Image, amount: float = 0.10) -> Image.Image:
    """Film-style split tone: cool shadows, warm highlights."""
    a = np.asarray(img, np.float32) / 255
    lum = (a @ np.array([0.299, 0.587, 0.114], np.float32))[..., None]
    shadow = np.clip(1 - lum * 2, 0, 1) * np.array([-0.6, 0.15, 0.55], np.float32)
    high = np.clip(lum * 2 - 1, 0, 1) * np.array([0.6, 0.2, -0.45], np.float32)
    a = np.clip(a + (shadow + high) * amount, 0, 1)
    return Image.fromarray((a * 255).astype(np.uint8))


def _load(src, grade=True, aspect=16 / 9) -> Image.Image:
    """src: a photo path, 'card:<name>' for a name card, or an int seed for an abstract background."""
    w, h = (2400, 1350) if aspect > 1 else (1350, 2400)
    if isinstance(src, int):
        return _abstract_bg(src, w, h)
    if str(src).startswith("card:"):
        return _name_card(str(src)[5:], w, h)
    if Path(src).name.startswith("logo_"):
        return _logo_card(src, w, h)
    img = Image.open(src).convert("RGB")
    if grade:  # light cinematic grade: a touch less saturation, a touch more contrast
        from PIL import ImageEnhance
        img = ImageEnhance.Color(img).enhance(0.9)
        img = ImageEnhance.Contrast(img).enhance(1.08)
        img = _teal_orange(img)
    if aspect > 1 and (img.width / img.height < 1.3 or img.width < 1500):
        return _framed(img, w, h)
    return img


def cover(img: Image.Image, w: int, h: int) -> Image.Image:
    s = max(w / img.width, h / img.height)
    return img.resize((math.ceil(img.width * s), math.ceil(img.height * s)), Image.LANCZOS)


class KenBurns:
    """Slow zoom + pan over a still photo."""
    OVER = 1.25

    def __init__(self, img: Image.Image, W: int, H: int, seed: int):
        self.W, self.H = W, H
        self.base = cover(img, int(W * self.OVER), int(H * self.OVER))
        rnd = random.Random(seed)
        zin = rnd.random() < 0.6
        self.z0, self.z1 = (1.0, 1.22) if zin else (1.22, 1.02)
        portrait_bias = -0.5 if img.height > img.width * 0.9 else 0.0  # keep faces in frame
        self.p0 = (rnd.uniform(-0.8, 0.8), rnd.uniform(-0.5, 0.3) + portrait_bias)
        self.p1 = (rnd.uniform(-0.8, 0.8), rnd.uniform(-0.5, 0.3) + portrait_bias)

    def frame(self, u: float) -> Image.Image:
        u = ease_io(u)
        z = self.z0 + (self.z1 - self.z0) * u
        ww, wh = self.W * self.OVER / z, self.H * self.OVER / z
        bw, bh = self.base.size
        px = self.p0[0] + (self.p1[0] - self.p0[0]) * u
        py = max(-1, min(1, self.p0[1] + (self.p1[1] - self.p0[1]) * u))
        cx = bw / 2 + px * (bw - ww) / 2
        cy = bh / 2 + py * (bh - wh) / 2
        return self.base.resize((self.W, self.H), Image.BILINEAR,
                                box=(cx - ww / 2, cy - wh / 2, cx + ww / 2, cy + wh / 2))


class Slideshow:
    """Ken Burns photos with crossfades. `shots` is [(start_seconds, source), ...] so each picture
    appears exactly when its subject is spoken; a plain list of sources is spread evenly."""

    def __init__(self, shots, W, H, dur, seed, xfade=0.5, blur=False):
        if shots and not isinstance(shots[0], tuple):
            shots = [(dur * i / len(shots), s) for i, s in enumerate(shots)]
        self.starts = [s for s, _ in shots] + [dur]
        self.kb = []
        for i, (_, src) in enumerate(shots):
            img = _load(src, aspect=W / H)
            if blur:
                img = img.filter(ImageFilter.GaussianBlur(18))
            self.kb.append(KenBurns(img, W, H, seed * 31 + i))
        self.xfade = xfade

    def frame(self, t: float) -> Image.Image:
        i = max(k for k in range(len(self.kb)) if self.starts[k] <= t or k == 0)
        a, b = self.starts[i], self.starts[i + 1]
        x = min(self.xfade, (b - a) / 3)
        img = self.kb[i].frame(min(max((t - a) / (b - a + x), 0), 1))
        # crossfade centred on the cut so the new subject lands right as it's spoken
        if x > 0 and i + 1 < len(self.kb) and t > b - x / 2:
            nxt = self.kb[i + 1].frame(0)
            img = Image.blend(img, nxt, min((t - (b - x / 2)) / x, 1))
        return img

    @property
    def cuts(self):
        return self.starts[1:-1]


# =====================================================================  GRAPHICS (16:9)

def _gradient_overlay(W, H, top=0.55, bottom=0.85, vignette=True) -> Image.Image:
    a = np.zeros((H, W), np.float32)
    y = np.linspace(0, 1, H)[:, None]
    a += np.clip((0.28 - y) / 0.28, 0, 1) ** 1.5 * top
    a += np.clip((y - 0.45) / 0.55, 0, 1) ** 1.6 * bottom
    if vignette:
        x = np.linspace(-1, 1, W)[None, :]
        yy = np.linspace(-1, 1, H)[:, None]
        a += np.clip(np.sqrt(x ** 2 + yy ** 2) - 0.75, 0, 1) * 0.6
    a = np.clip(a, 0, 0.92)
    ov = np.zeros((H, W, 4), np.uint8)
    ov[..., 3] = (a * 255).astype(np.uint8)
    return Image.fromarray(ov, "RGBA")


def _static_overlay_169(W, H, today: date, dim: float = 0.0) -> Image.Image:
    ov = _gradient_overlay(W, H)
    if dim:
        ov = Image.alpha_composite(Image.new("RGBA", (W, H), (0, 0, 0, int(255 * dim))), ov)
    d = ImageDraw.Draw(ov)
    # channel bug
    name = config.CHANNEL_NAME.upper()
    f = font(30)
    tw = int(f.getlength(name))
    d.rounded_rectangle([60, 46, 60 + tw + 64, 98], 8, fill=(0, 0, 0, 170))
    d.ellipse([78, 63, 96, 81], fill=HOT)
    d.text((108, 72), name, font=f, fill=WHITE, anchor="lm")
    # date bug
    ds = today.strftime("%b %d, %Y").upper()
    dw = int(font(28).getlength(ds))
    d.rounded_rectangle([W - 60 - dw - 40, 48, W - 60, 96], 8, fill=(0, 0, 0, 150))
    d.text((W - 80, 72), ds, font=font(28), fill=(220, 225, 240), anchor="rm")
    # ticker band
    d.rectangle([0, H - 64, W, H], fill=(6, 8, 18, 235))
    d.rectangle([0, H - 64, 230, H], fill=HOT + (255,))
    d.text((115, H - 32), "AI NEWS", font=font(30), fill=WHITE, anchor="mm")
    return ov


def _ticker_strip(headlines: list[str], h=64) -> Image.Image:
    text = "     •     ".join(h_.upper() for h_ in headlines) + "     •     "
    f = font(28)
    w = int(f.getlength(text)) + 1
    strip = Image.new("RGBA", (w * 2, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(strip)
    for k in (0, w):
        d.text((k, h // 2), text, font=f, fill=(235, 238, 248), anchor="lm")
    return strip


def _lower_third(headline: str, tag: str, max_w=1300) -> Image.Image:
    ft = font(30)
    fh = fit_font(headline, True, 66, 46, max_w - 80, 2)
    lines = wrap_px(headline, fh, max_w - 80, 3)
    lh = int(fh.size * 1.27)
    tag_w = int(ft.getlength(tag)) + 40
    box_w = int(max(fh.getlength(l) for l in lines)) + 80
    box_h = lh * len(lines) + 34
    img = Image.new("RGBA", (max(box_w, tag_w) + 12, box_h + 56), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, tag_w, 50], fill=HOT)
    d.text((20, 25), tag, font=ft, fill=WHITE, anchor="lm")
    d.rectangle([0, 56, box_w, 56 + box_h], fill=(250, 250, 252, 245))
    d.rectangle([0, 56, 12, 56 + box_h], fill=ACCENT)
    for i, l in enumerate(lines):
        d.text((40, 56 + 17 + i * lh), l, font=fh, fill=INK)
    return img


def _fact_card(text: str, k: int) -> Image.Image:
    f = fit_font(text, True, 38, 28, 560, 2)
    lines = wrap_px(text, f, 560, 3)
    lh = int(f.size * 1.37)
    w = int(max(f.getlength(l) for l in lines)) + 110
    h = lh * len(lines) + 44
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, w, h], 14, fill=(8, 12, 28, 215), outline=ACCENT + (200,), width=3)
    d.text((34, h // 2), "›", font=font(60), fill=ACCENT, anchor="lm")
    for i, l in enumerate(lines):
        d.text((76, 22 + i * lh), l, font=f, fill=WHITE)
    return img


# =====================================================================  SCENE RENDERERS

class Pipe:
    def __init__(self, out: Path, W: int, H: int):
        self.p = subprocess.Popen([FFMPEG, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                                   "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-vf", "noise=alls=5:allf=t", "-c:v", "libx264",
                                   "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", str(out)],
                                  stdin=subprocess.PIPE)

    def write(self, img: Image.Image):
        self.p.stdin.write(img.tobytes())

    def close(self):
        self.p.stdin.close()
        if self.p.wait() != 0:
            raise RuntimeError("ffmpeg failed while encoding a scene")


def _flash(img: Image.Image, t: float, color=WHITE, length=0.22) -> Image.Image:
    if t < length:
        return Image.blend(img, Image.new("RGB", img.size, color), 0.7 * (1 - t / length))
    return img


def _punch(img: Image.Image, t: float, dur: float, length=0.45, end=0.22) -> Image.Image:
    """Scene changes: the shot lands with a quick push (1.07x -> 1x) out of a dip, and the last
    moments ease forward into the next whoosh, like a cut in a trailer."""
    W, H = img.size
    if t < length:
        a = ease_out(t / length)
        z, dark = 1.07 - 0.07 * a, 0.55 * (1 - a)
    elif t > dur - end:
        a = ease_io((t - (dur - end)) / end)
        z, dark = 1 + 0.035 * a, 0.35 * a
    else:
        return img
    if z > 1.001:
        cw, ch = W / z, H / z
        img = img.resize((W, H), Image.BILINEAR, box=((W - cw) / 2, (H - ch) / 2, (W + cw) / 2, (H + ch) / 2))
    if dark > 0.01:
        img = Image.blend(img, Image.new("RGB", (W, H)), dark)
    return img


def _card_times(bullets: list[str], beats: list[str], beat_times: list[float]) -> list[float]:
    """When each fact card appears: at the beat that says the same thing (most shared words),
    so the card pops up as the voice reaches that point."""
    def words(x):
        return set(re.findall(r"[a-z0-9$%]{3,}", x.lower()))
    out, used = [], set()
    for k, b in enumerate(bullets):
        scores = [(len(words(b) & words(bt)), -j) for j, bt in enumerate(beats) if j not in used and j > 0]
        j = -max(scores)[1] if scores and max(scores)[0] >= 2 else min(k + 1, len(beats) - 1)
        used.add(j)
        out.append(beat_times[j])
    for k in range(1, len(out)):  # keep them in order, at least 2.5 s apart
        out[k] = max(out[k], out[k - 1] + 2.5)
    return out


def _like_badge() -> Image.Image:
    f = font(34)
    text = "LIKE  ·  SUBSCRIBE"
    w = int(f.getlength(text)) + 130
    img = Image.new("RGBA", (w, 72), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, w, 72], 36, fill=HOT + (245,))
    # simple thumbs-up icon
    d.rounded_rectangle([30, 32, 44, 58], 3, fill=WHITE)
    d.rounded_rectangle([48, 30, 76, 58], 6, fill=WHITE)
    d.polygon([(52, 32), (58, 12), (66, 14), (64, 32)], fill=WHITE)
    d.text((96, 36), text, font=f, fill=WHITE, anchor="lm")
    return img


def _theme(spec: dict):
    """Each edition (show) has its own accent colour; scenes render in separate processes."""
    global ACCENT
    if spec.get("accent"):
        ACCENT = tuple(spec["accent"])


def render_long_scene(spec: dict) -> str:
    _theme(spec)
    W, H = 1920, 1080
    today = date.fromisoformat(spec["date"])
    n = spec["frames"]
    dur = n / FPS
    kind = spec["kind"]
    dim = 0.35 if kind in ("intro", "outro") else 0.0
    overlay = _static_overlay_169(W, H, today, dim)
    ticker = _ticker_strip(spec["ticker"])
    tick_w = ticker.width // 2
    show = Slideshow(spec["photos"], W, H, dur, spec["seed"],
                     xfade=0.15 if kind == "intro" else 0.6, blur=(kind == "outro"))

    if kind == "story":
        lt = _lower_third(spec["headline"], spec["tag"])
        cards = [_fact_card(b, k) for k, b in enumerate(spec["bullets"])]
        card_t = _card_times(spec["bullets"], spec.get("beats", []), spec.get("beat_times", [])) \
            if spec.get("beat_times") and len(spec["beat_times"]) > 1 else \
            [1.2 + k * max(dur - 1.6, 1) / max(len(cards), 1) for k in range(len(cards))]
    elif kind == "intro":
        title = Image.new("RGBA", (1700, 420), (0, 0, 0, 0))
        d = ImageDraw.Draw(title)
        hook = (spec.get("hook") or "TODAY IN AI").upper()
        fh = fit_font(hook, "black", 170, 96, 1640, 1)
        d.text((850, 120), hook, font=fh, fill=WHITE, anchor="mm", stroke_width=5, stroke_fill=(0, 0, 0))
        show_name = spec.get("show") or "TODAY IN AI"
        d.text((850, 265), show_name, font=font(58, "black"), fill=ACCENT, anchor="mm")
        d.text((850, 345), today.strftime("%A, %B %d").upper() + f"  ·  {spec['count']} AI STORIES",
               font=font(40, False), fill=(210, 215, 230), anchor="mm")
    else:
        title = Image.new("RGBA", (1400, 420), (0, 0, 0, 0))
        d = ImageDraw.Draw(title)
        d.rounded_rectangle([400, 60, 1000, 190], 20, fill=HOT)
        d.text((700, 125), "SUBSCRIBE", font=font(84, "black"), fill=WHITE, anchor="mm")
        d.text((700, 270), "AI news. Every single day.", font=font(56), fill=WHITE, anchor="mm")

    like = _like_badge() if spec.get("like_prompt") else None
    pipe = Pipe(Path(spec["out"]), W, H)
    for i in range(n):
        t = i / FPS
        frame = show.frame(t)
        if kind != "intro":
            frame = _punch(frame, t, dur)
        frame.paste(overlay, (0, 0), overlay)
        if kind == "story":
            x = int(-lt.width + (80 + lt.width) * ease_out((t - 0.35) / 0.45))
            frame.paste(lt, (x, H - 64 - 40 - lt.height), lt)
            shown = [k for k, ct in enumerate(card_t) if ct <= t]
            if shown and t < dur - 0.3:
                k = shown[-1]
                c = cards[k]
                cx = int(W - 70 - c.width + (c.width + 80) * (1 - ease_out((t - card_t[k]) / 0.35)))
                frame.paste(c, (cx, 140), c)
        else:
            a = ease_out((t - 0.15) / 0.6)
            if a > 0:
                s = 1.12 - 0.12 * a
                tt = title.resize((int(title.width * s), int(title.height * s)), Image.BILINEAR)
                if a < 1:
                    alpha = tt.getchannel("A").point(lambda v: int(v * a))
                    tt.putalpha(alpha)
                frame.paste(tt, ((W - tt.width) // 2, (H - tt.height) // 2 - 20), tt)
        if like is not None and 3.0 <= t <= 8.0:  # pops in, holds 5 s, slides away
            a = ease_out((t - 3.0) / 0.35) * (1 - ease_out((t - 7.6) / 0.4))
            frame.paste(like, (int(-like.width + (60 + like.width) * a), 130), like)  # top-left, clear of other graphics
        off = int((spec["t0"] + t) * 110) % tick_w
        strip = ticker.crop((off, 0, off + W - 230, ticker.height))
        frame.paste(strip, (230, H - 64), strip)
        if kind == "intro":
            cut_t = t - max([0.0] + [c for c in show.cuts if c <= t])
            frame = _flash(frame, cut_t, length=0.12) if t > 0.1 else Image.blend(frame, Image.new("RGB", (W, H)), 1 - t / 0.1)
        pipe.write(frame)
    pipe.close()
    return spec["out"]


# =====================================================================  SHORT (9:16)

def _caption_chunks(words, max_words=3):
    chunks, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) >= max_words or re.search(r"[.,!?;:]$", w[2]):
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    return chunks


def _caption_img(chunk, hi: int, size=92) -> Image.Image:
    words = [w[2].upper() for w in chunk]
    while True:  # wrap word by word; shrink the font until every line fits inside the frame
        f = font(size, "black")
        space = f.getlength(" ")
        widths = [f.getlength(w) + 18 for w in words]  # + outline
        lines, cur, cw = [], [], 0.0
        for i, wd in enumerate(widths):
            if cur and cw + space + wd > 960:
                lines.append(cur)
                cur, cw = [], 0.0
            cw += (space if cur else 0) + wd
            cur.append(i)
        lines.append(cur)
        if (len(lines) <= 2 and max(widths) <= 960) or size <= 52:
            break
        size -= 6
    img = Image.new("RGBA", (1080, (size + 30) * len(lines) + 30), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for li, idxs in enumerate(lines):
        lw = sum(widths[i] for i in idxs) + space * (len(idxs) - 1)
        x = (1080 - lw) / 2
        for i in idxs:
            y = 15 + li * (size + 30)
            if re.search(r"[0-9$%]", words[i]):  # numbers are the facts people remember: circle them
                d.rounded_rectangle([x - 14, y - 8, x + widths[i] - 4, y + size + 14], radius=(size + 22) // 2,
                                    outline=ACCENT, width=7)
            d.text((x, y), words[i], font=f, fill=(255, 225, 0) if i == hi else WHITE,
                   stroke_width=9, stroke_fill=(0, 0, 0))
            x += widths[i] + space
    return img


def _short_overlay(today: date) -> Image.Image:
    W, H = 1080, 1920
    ov = _gradient_overlay(W, H, top=0.75, bottom=0.9, vignette=False)
    d = ImageDraw.Draw(ov)
    label = f"AI NEWS  ·  {today:%b %d}".upper()
    lw = int(font(34).getlength(label))
    d.rounded_rectangle([(W - lw) // 2 - 30, 110, (W + lw) // 2 + 30, 170], 30, fill=HOT)
    d.text((W // 2, 140), label, font=font(34), fill=WHITE, anchor="mm")
    d.rectangle([0, H - 14, W, H], fill=(255, 255, 255, 60))
    return ov


def _short_headline(text: str) -> Image.Image:
    f = fit_font(text, True, 62, 42, 900, 3)
    lines = wrap_px(text, f, 900, 4)
    lh = int(f.size * 1.23)
    h = lh * len(lines) + 40
    img = Image.new("RGBA", (1000, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, 1000, h], 18, fill=(250, 250, 252, 240))
    for i, l in enumerate(lines):
        d.text((500, 20 + i * lh + lh // 2), l, font=f, fill=INK, anchor="mm")
    return img


def render_short_scene(spec: dict) -> str:
    _theme(spec)
    W, H = 1080, 1920
    today = date.fromisoformat(spec["date"])
    n = spec["frames"]
    dur = n / FPS
    overlay = _short_overlay(today)
    show = Slideshow(spec["photos"], W, H, dur, spec["seed"], xfade=0)  # hard cuts
    head = _short_headline(spec["headline"]) if spec.get("headline") else None
    words = [(a + LEAD_SHORT, b + LEAD_SHORT, w) for a, b, w in spec["words"]]
    chunks = _caption_chunks(words)
    cache = {}
    pipe = Pipe(Path(spec["out"]), W, H)
    for i in range(n):
        t = i / FPS
        frame = _punch(show.frame(t), t, dur, length=0.3, end=0.15)
        since = t - max([c for c in show.cuts if c <= t], default=-9)
        if since < 0.22:  # every cut lands with a quick zoom
            z = 1.06 - 0.06 * ease_out(since / 0.22)
            cw, ch = W / z, H / z
            frame = frame.resize((W, H), Image.BILINEAR, box=((W - cw) / 2, (H - ch) / 2, (W + cw) / 2, (H + ch) / 2))
        frame.paste(overlay, (0, 0), overlay)
        if head:
            y = int(230 - 40 * (1 - ease_out(t / 0.35)))
            frame.paste(head, ((W - head.width) // 2, y), head)
        # current caption chunk
        ci = None
        for k, ch in enumerate(chunks):
            if ch[0][0] <= t:
                ci = k
        if ci is not None and t <= chunks[ci][-1][1] + 0.6:
            ch = chunks[ci]
            hi = max(j for j, w in enumerate(ch) if w[0] <= t)
            key = (ci, hi)
            if key not in cache:
                cache[key] = _caption_img(ch, hi)
            cap = cache[key]
            pop = ease_out((t - ch[0][0]) / 0.12)
            if pop < 1:
                s = 0.8 + 0.2 * pop
                cap = cap.resize((int(cap.width * s), int(cap.height * s)), Image.BILINEAR)
            frame.paste(cap, ((W - cap.width) // 2, 1180 - cap.height // 2), cap)
        prog = (spec["t0"] + t) / spec["total"]
        ImageDraw.Draw(frame).rectangle([0, H - 14, int(W * prog), H], fill=ACCENT)
        pipe.write(frame)
    pipe.close()
    return spec["out"]


LEAD_SHORT = 0.15


# =====================================================================  AUDIO

def _midi(m):
    return 440 * 2 ** ((m - 69) / 12)


def _add(out, start, sig):
    start = int(start)
    if start >= len(out):
        return
    end = min(len(out), start + len(sig))
    out[start:end] += sig[: end - start]


def synth_music(seconds: float, bpm=100, busy=False, seed=0) -> np.ndarray:
    """A royalty-free, procedurally generated 'newsroom' bed: pad + bass + pulse + arp."""
    rng = np.random.default_rng(seed)
    beat = 60 / bpm
    bar = 4 * beat
    out = np.zeros(int((seconds + 2) * SR), np.float32)
    prog = [[57, 60, 64], [53, 57, 60], [48, 52, 55], [55, 59, 62]]  # Am F C G
    if seed % 2:
        prog = [[50, 53, 57], [46, 50, 53], [53, 57, 60], [48, 52, 55]]  # Dm Bb F C
    tb = np.arange(int((bar + 1.2) * SR)) / SR
    env = np.minimum(1, tb / 0.5) * np.clip((bar + 1.2 - tb) / 1.2, 0, 1)
    tt = np.arange(int(0.6 * SR)) / SR
    kick = np.sin(2 * np.pi * np.cumsum(45 + 80 * np.exp(-tt * 35)) / SR) * np.exp(-tt * 13)
    hat_n = int(0.05 * SR)
    for b in range(int(seconds / bar) + 1):
        chord = prog[b % 4]
        s = b * bar * SR
        pad = sum(np.sin(2 * np.pi * _midi(m + 12) * tb) + 0.6 * np.sin(2 * np.pi * _midi(m + 12) * 1.004 * tb)
                  + 0.15 * np.sin(2 * np.pi * _midi(m + 24) * tb) for m in chord)
        _add(out, s, (pad * env * 0.05).astype(np.float32))
        for bt in (0, 1.5, 2, 3.5):
            _add(out, s + bt * beat * SR, np.sin(2 * np.pi * _midi(chord[0] - 12) * tt) * np.exp(-tt * 4) * 0.28)
        for k in range(4):
            _add(out, s + k * beat * SR, kick * 0.32)
        for k in range(16 if busy else 8):
            step = beat / (4 if busy else 2)
            if not busy and k % 2 == 0:
                continue
            h = np.diff(rng.standard_normal(hat_n + 1)) * np.exp(-np.arange(hat_n) / SR * 140) * 0.05
            _add(out, s + k * step * SR, h)
        arp = chord + [chord[1] + 12]
        for k in range(8):
            note = _midi(arp[k % 4] + 12)
            _add(out, s + k * beat / 2 * SR, np.sin(2 * np.pi * note * tt) * np.exp(-tt * 9) * 0.06)
    out = out[: int(seconds * SR)]
    fade = int(1.5 * SR)
    out[-fade:] *= np.linspace(1, 0, fade)
    return out / (np.abs(out).max() + 1e-9)


def _music(seconds: float, busy: bool, seed: int) -> np.ndarray:
    tracks = sorted((config.ROOT / "assets" / "music").glob("*.mp3")) if (config.ROOT / "assets" / "music").exists() else []
    if tracks:
        m = decode(tracks[seed % len(tracks)])
        m = np.tile(m, int(seconds * SR / len(m)) + 1)[: int(seconds * SR)]
        return m / (np.abs(m).max() + 1e-9)
    return synth_music(seconds, busy=busy, seed=seed)


@lru_cache(maxsize=1)
def _whoosh() -> np.ndarray:
    n = int(0.7 * SR)
    x = np.random.default_rng(7).standard_normal(n)
    y = np.zeros(n)
    acc = 0.0
    for i in range(n):  # one-pole lowpass with a rising cutoff
        fc = 300 + 6000 * (i / n) ** 2
        a = 1 - math.exp(-2 * math.pi * fc / SR)
        acc += a * (x[i] - acc)
        y[i] = acc
    env = np.sin(np.linspace(0, np.pi, n)) ** 2 * np.linspace(0.4, 1, n)
    return (y * env / np.abs(y).max()).astype(np.float32)


@lru_cache(maxsize=1)
def _riser() -> np.ndarray:
    """Rising sweep under the Short's first second: energy from frame one."""
    n = int(1.0 * SR)
    t = np.arange(n) / SR
    f = 180 + 900 * (t / t[-1]) ** 2
    tone = np.sin(2 * np.pi * np.cumsum(f) / SR) * 0.5 + np.sin(4 * np.pi * np.cumsum(f) / SR) * 0.2
    noise = np.random.default_rng(5).standard_normal(n) * 0.25
    env = (t / t[-1]) ** 1.5 * np.clip((t[-1] - t) / 0.08, 0, 1)
    return ((tone + noise) * env).astype(np.float32)


@lru_cache(maxsize=1)
def _impact() -> np.ndarray:
    t = np.arange(int(1.6 * SR)) / SR
    boom = np.sin(2 * np.pi * (40 + 30 * np.exp(-t * 6)) * t) * np.exp(-t * 2.5)
    noise = np.random.default_rng(3).standard_normal(len(t)) * np.exp(-t * 18) * 0.3
    return (boom + noise).astype(np.float32) / 1.3


def mix(scenes: list[dict], total: float, lead: float, music_level: float, busy: bool, seed: int, out: Path):
    n = int(total * SR) + SR
    voice = np.zeros(n, np.float32)
    for s in scenes:
        _add(voice, (s["t0"] + lead) * SR, decode(Path(s["audio"])) * 0.9)
    music = np.zeros(n, np.float32)
    music[: int(total * SR)] = _music(total, busy, seed)
    # sidechain duck: music drops while the voice is talking
    blk = 480
    env = np.abs(voice[: n // blk * blk]).reshape(-1, blk).max(1)
    env = np.convolve(env, np.ones(25) / 25, mode="same")
    gain = 1 - 0.6 * np.clip(env / 0.08, 0, 1)
    music[: len(gain) * blk] *= np.repeat(gain, blk)
    fx = np.zeros(n, np.float32)
    _add(fx, 0, _impact() * 0.55)
    if busy:  # the Short
        _add(fx, 0, _riser() * 0.3)
    for s in scenes[1:]:
        _add(fx, (s["t0"] - 0.45) * SR, _whoosh() * 0.35)
    track = voice + music * music_level + fx
    track = track[: int(total * SR)]
    track /= max(np.abs(track).max(), 1e-9) / 0.95
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((track * 32767).astype(np.int16).tobytes())
    return out


# =====================================================================  ASSEMBLY

def _concat_and_mux(scene_files: list[str], audio: Path, out: Path) -> Path:
    listfile = out.with_suffix(".list.txt")
    listfile.write_text("".join(f"file '{Path(f).resolve()}'\n" for f in scene_files))
    silent = out.with_suffix(".silent.mp4")
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listfile),
                    "-c", "copy", str(silent)], check=True)
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(silent), "-i", str(audio), "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "192k",
                    "-ar", "48000", "-shortest", "-movflags", "+faststart", str(out)], check=True)
    listfile.unlink()
    silent.unlink()
    return out


def thumbnail(text: str, tag: str, photo, today: date, path: Path) -> Path:
    W, H = 1280, 720
    if photo:  # subject on the right, text on the left
        raw = Image.open(photo).convert("RGB")
        img = Image.blend(cover(raw, W, H).crop((0, 0, W, H)).filter(ImageFilter.GaussianBlur(20)),
                          Image.new("RGB", (W, H)), 0.4)
        if raw.width / raw.height < 1.5:
            fg = raw.resize((int(raw.width * H / raw.height), H), Image.LANCZOS)
            img.paste(fg, (W - fg.width, 0))
        else:
            img = cover(raw, W, H)
            img = img.crop((img.width - W, 0, img.width, H))
    else:
        img = cover(_load(1), W, H).crop((0, 0, W, H))
    ov = np.zeros((H, W, 4), np.uint8)
    x = np.linspace(0, 1, W)[None, :]
    ov[..., 3] = (np.clip(1.15 - x * 1.3, 0.15, 0.92) * 255).astype(np.uint8).repeat(H, 0)
    ovi = Image.fromarray(ov, "RGBA")
    img.paste(ovi, (0, 0), ovi)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 18, H], fill=ACCENT)  # the show's colour
    tw = int(font(40).getlength(tag)) + 36
    d.rectangle([60, 56, 60 + tw, 110], fill=HOT)
    d.text((78, 83), tag, font=font(40), fill=WHITE, anchor="lm")
    f = fit_font(text.upper(), "black", 118, 70, 760, 3)
    lines = wrap_px(text.upper(), f, 760, 4)
    y = 150
    for i, l in enumerate(lines):
        d.text((60, y), l, font=f, fill=(255, 225, 0) if i == len(lines) - 1 else WHITE,
               stroke_width=6, stroke_fill=(0, 0, 0))
        y += int(f.size * 1.17)
    d.text((60, H - 50), f"{config.CHANNEL_NAME.upper()}  ·  {today:%b %d}".upper(), font=font(34),
           fill=(230, 232, 240), anchor="lm")
    img.save(path, "JPEG", quality=92)
    return path


def _beat_shots(starts, dur_audio, visuals, lead):
    """Turn beat start times + each beat's pictures into [(time, source)] cuts.
    A long beat with 2+ pictures of its subject cuts between them."""
    shots = []
    ends = starts[1:] + [dur_audio]
    for k, (a, b) in enumerate(zip(starts, ends)):
        pics = visuals[k]
        t0 = 0.0 if k == 0 else lead + a
        t1 = lead + b
        n = 2 if (len(pics) > 1 and t1 - t0 > 6) else 1
        for j in range(n):
            shots.append((t0 + (t1 - t0) * j / n, pics[j % len(pics)]))
    return shots


def _short_shots(starts, dur_audio, visuals, lead, every=2.2):
    """Shorts cut every ~2 seconds (what keeps people watching on the Shorts feed). The pictures
    stay on the beat's subject: its other photos, or the same photo framed differently."""
    shots = []
    ends = starts[1:] + [dur_audio]
    for k, (a, b) in enumerate(zip(starts, ends)):
        pics = visuals[k]
        t0 = 0.0 if k == 0 else lead + a
        t1 = lead + b
        n = max(1, round((t1 - t0) / every))
        for j in range(n):
            shots.append((t0 + (t1 - t0) * j / n, pics[j % len(pics)]))
    return shots


def build_all(episode, find_visual, today: date, workdir: Path, edition: str = "") -> dict:
    """find_visual(subject, kind) -> list of picture sources for that subject (photo paths,
    logo paths, or 'card:<name>'). Returns paths of the episode, the Short and the thumbnail."""
    work = workdir / "parts"
    work.mkdir(parents=True, exist_ok=True)
    show, accent = config.SHOWS.get(edition, ("", None))
    global ACCENT
    if accent:
        ACCENT = accent  # for the thumbnail, made in this process
    countdown = edition == "evening"
    stories = episode.stories
    n = len(stories)
    ticker = [s.headline for s in stories]
    rot = {}

    def pics(subject, kind):
        """Rotate through a subject's pictures so repeated mentions get a different photo."""
        lst = find_visual(subject, kind)
        k = rot.get(subject, 0)
        rot[subject] = k + 1
        return lst[k % len(lst):] + lst[: k % len(lst)]

    print("  recording voice-over + matching pictures to each beat")
    specs, t = [], 0.0
    story_first = []
    for i, s in enumerate(stories, 1):
        starts, _, d = voice_track([b.text for b in s.beats], work / f"s{i:02d}.wav")
        shots = _beat_shots(starts, d, [pics(b.visual, b.visual_kind) for b in s.beats], LEAD)
        story_first.append(shots[0][1])
        specs.append(dict(kind="story", name=f"s{i:02d}", dur_audio=d, photos=shots, headline=s.headline,
                          beats=[b.text for b in s.beats], beat_times=[LEAD + a for a in starts],
                          bullets=s.bullets[:3], tag=(f"#{n - i + 1}" if countdown else f"{i:02d}/{n:02d}") + f"  ·  {s.category.upper()[:18]}"))
    _, _, d = voice_track([episode.intro], work / "intro.wav")
    specs.insert(0, dict(kind="intro", name="intro", dur_audio=d, photos=story_first, count=n, hook=episode.thumbnail_text,
                         show=show))
    if len(specs) > 2:
        specs[2]["like_prompt"] = True  # a like/subscribe nudge early in the second story
    _, _, d = voice_track([episode.outro], work / "outro.wav")
    specs.append(dict(kind="outro", name="outro", dur_audio=d, photos=story_first[:3]))
    for k, sp in enumerate(specs):
        frames = round((LEAD + sp["dur_audio"] + TAIL) * FPS)
        sp.update(frames=frames, t0=t, date=today.isoformat(), ticker=ticker, seed=k, accent=accent,
                  out=str(work / f"{sp['name']}.mp4"), audio=str(work / f"{sp['name']}.wav"))
        t += frames / FPS
    long_total = t
    chapters = [(sp["t0"], "Intro" if sp["kind"] == "intro" else "Wrap-up" if sp["kind"] == "outro" else
                 (sp["tag"].split()[0] + " " if countdown else "") + sp["headline"]) for sp in specs]

    # ---- Short: hook, beats grouped by story (one scene per story), cta
    groups = [("sh_hook", None, [(episode.short_hook, episode.short_hook_visual, episode.short_hook_visual_kind)])]
    for b in episode.short_beats:
        if not 1 <= b.story_index <= n:
            continue
        if groups[-1][1] == b.story_index:
            groups[-1][2].append((b.text, b.visual, b.visual_kind))
        else:
            groups.append((f"sh_{len(groups)}", b.story_index, [(b.text, b.visual, b.visual_kind)]))
    groups.append(("sh_cta", None, [(episode.short_cta, None, None)]))
    sspecs, t = [], 0.0
    for name, si, parts in groups:
        starts, words, d = voice_track([p[0] for p in parts], work / f"{name}.wav", rate="+10%")
        vis = [pics(v, k) if v else story_first[:2] for _, v, k in parts]
        shots = _short_shots(starts, d, vis, LEAD_SHORT)
        frames = round((LEAD_SHORT + d + 0.35) * FPS)
        sspecs.append(dict(frames=frames, t0=t, date=today.isoformat(), photos=shots, accent=accent,
                           headline=stories[si - 1].headline if si else None, words=words,
                           out=str(work / f"{name}.mp4"), audio=str(work / f"{name}.wav"), seed=100 + len(sspecs)))
        t += frames / FPS
    short_total = t
    for sp in sspecs:
        sp["total"] = short_total

    print(f"  rendering {len(specs) + len(sspecs)} scenes ({long_total / 60:.1f} min video + {short_total:.0f}s Short)")
    cpus = os.cpu_count() or 4
    with ProcessPoolExecutor(max_workers=cpus - 2 if cpus > 4 else cpus) as ex:  # cloud runners have 2-4 cores
        long_jobs = [ex.submit(render_long_scene, sp) for sp in specs]
        short_jobs = [ex.submit(render_short_scene, sp) for sp in sspecs]
        long_files = [j.result() for j in long_jobs]
        short_files = [j.result() for j in short_jobs]

    print("  mixing audio")
    seed = today.toordinal()
    mix(specs, long_total, LEAD, 0.22, False, seed, work / "long_mix.wav")
    mix(sspecs, short_total, LEAD_SHORT, 0.26, True, seed + 1, work / "short_mix.wav")
    video = _concat_and_mux(long_files, work / "long_mix.wav", workdir / "video.mp4")
    short = _concat_and_mux(short_files, work / "short_mix.wav", workdir / "short.mp4")
    thumb_pics = [p for p in find_visual(episode.thumbnail_visual, episode.thumbnail_visual_kind)
                  if isinstance(p, str) and not p.startswith("card:") and not Path(p).name.startswith("logo_")]
    thumb = thumbnail(episode.thumbnail_text, show or stories[0].category.upper()[:18],
                      thumb_pics[0] if thumb_pics else None, today, workdir / "thumbnail.jpg")
    return {"video": video, "short": short, "thumbnail": thumb, "long_seconds": long_total, "short_seconds": short_total,
            "chapters": chapters}
