"""Brand system: colours, fonts and drawing primitives shared by visuals, thumbnails and brand assets."""
from __future__ import annotations
import random
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from core.config import ROOT

CHARCOAL = (21, 25, 35)
CHARCOAL_2 = (33, 38, 52)
RED = (214, 40, 57)
WHITE = (244, 241, 234)
GOLD = (214, 168, 75)
BLACK = (8, 9, 12)
HEX = {"charcoal": "#151923", "red": "#D62839", "white": "#F4F1EA", "gold": "#D6A84B"}

FONTS = ROOT / "assets" / "fonts"
DISPLAY = FONTS / "Anton-Regular.ttf"          # headlines / thumbnails
BODY_BOLD = FONTS / "Hind-Bold.ttf"            # Hinglish + Devanagari body / subtitles
BODY_SEMI = FONTS / "Hind-SemiBold.ttf"
BODY = FONTS / "Hind-Regular.ttf"
NUMERIC = FONTS / "Teko.ttf"                   # numbers, kickers, dates


@lru_cache(maxsize=256)
def font(path, size: int) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(path), size)
    if path == NUMERIC:
        try:
            f.set_variation_by_axes([600])
        except Exception:
            pass
    return f


def gradient(w: int, h: int, top=CHARCOAL_2, bottom=CHARCOAL, radial: bool = True) -> Image.Image:
    img = Image.new("RGB", (w, h), bottom)
    if radial:
        mask = Image.radial_gradient("L").resize((w, h))
        top_img = Image.new("RGB", (w, h), top)
        img = Image.composite(img, top_img, mask)
    return img


def grain(img: Image.Image, amount: int = 10, seed: int = 0) -> Image.Image:
    rnd = random.Random(seed)
    w, h = img.size
    small = Image.new("L", (w // 4, h // 4))
    small.putdata([128 + rnd.randint(-amount, amount) for _ in range((w // 4) * (h // 4))])
    noise = small.resize((w, h), Image.BILINEAR).convert("RGB")
    return Image.blend(img, noise, 0.06)


def vignette(img: Image.Image, strength: float = 0.55) -> Image.Image:
    w, h = img.size
    mask = Image.radial_gradient("L").resize((w, h)).point(lambda v: int(v * strength))
    return Image.composite(Image.new("RGB", (w, h), BLACK), img, mask)


def wrap(draw: ImageDraw.ImageDraw, text: str, f, max_w: int) -> list[str]:
    lines, cur = [], ""
    for w in text.split():
        t = f"{cur} {w}".strip()
        if draw.textlength(t, font=f) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def fit_text(draw, text: str, path, max_w: int, max_h: int, start: int, min_size: int = 20, spacing: float = 1.1):
    size = start
    while size > min_size:
        f = font(path, size)
        lines = wrap(draw, text, f, max_w)
        lh = int(size * spacing)
        if lh * len(lines) <= max_h and all(draw.textlength(l, font=f) <= max_w for l in lines):
            return f, lines, lh
        size -= 4
    f = font(path, min_size)
    return f, wrap(draw, text, f, max_w), int(min_size * spacing)


def shadow_text(img: Image.Image, xy, text: str, f, fill=WHITE, shadow=BLACK, offset: int = 4, blur: int = 6, stroke: int = 0, stroke_fill=BLACK):
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.text((xy[0] + offset, xy[1] + offset), text, font=f, fill=shadow + (200,), stroke_width=stroke, stroke_fill=shadow)
    layer = layer.filter(ImageFilter.GaussianBlur(blur))
    img.paste(layer, (0, 0), layer)
    ImageDraw.Draw(img).text(xy, text, font=f, fill=fill, stroke_width=stroke, stroke_fill=stroke_fill)


def chip(img: Image.Image, xy, text: str, f, bg=RED, fg=WHITE, pad=(18, 8)):
    d = ImageDraw.Draw(img)
    l, t, r, b = d.textbbox((0, 0), text, font=f)
    w, h = r - l + pad[0] * 2, b - t + pad[1] * 2
    d.rectangle([xy[0], xy[1], xy[0] + w, xy[1] + h], fill=bg)
    d.text((xy[0] + pad[0] - l, xy[1] + pad[1] - t), text, font=f, fill=fg)
    return w, h


def logo_mark(size: int) -> Image.Image:
    """Original mark: charcoal square, red 'clapper' slash, gold receipt-tear edge, 'SKS' monogram."""
    s = size
    img = Image.new("RGBA", (s, s), CHARCOAL + (255,))
    d = ImageDraw.Draw(img)
    # red clapper band with diagonal stripes
    band_h = int(s * 0.2)
    d.rectangle([0, 0, s, band_h], fill=RED)
    stripe_w = s // 6
    for i in range(-1, 8):
        x = i * stripe_w
        d.polygon([(x, 0), (x + stripe_w // 2, 0), (x + stripe_w // 2 - band_h // 2, band_h), (x - band_h // 2, band_h)], fill=CHARCOAL)
    # receipt zig-zag (gold) at bottom
    zz = int(s * 0.06)
    y0 = s - int(s * 0.16)
    pts = [(0, y0)]
    n = 10
    for i in range(n + 1):
        pts.append((i * s / n, y0 + (zz if i % 2 else 0)))
    pts += [(s, s), (0, s)]
    d.polygon(pts, fill=GOLD)
    # monogram
    f = font(DISPLAY, int(s * 0.42))
    txt = "SKS"
    l, t, r, b = d.textbbox((0, 0), txt, font=f)
    d.text(((s - (r - l)) / 2 - l, band_h + (y0 - band_h - (b - t)) / 2 - t), txt, font=f, fill=WHITE)
    return img
