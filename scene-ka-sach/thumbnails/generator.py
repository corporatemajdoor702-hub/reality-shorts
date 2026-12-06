"""Three thumbnail concepts per video (1280x720), automatic scoring, best pick.

Concepts:
  A  hero      — licensed subject photo framed right, 2-4 word headline left, gold key word
  B  receipt   — "receipt" paper strip motif carrying the headline (brand signature), photo behind
  C  type      — bold typographic / stat-led layout with red bar and gold accent
Only licensed photos (Commons/Pexels) are used; no fabricated expressions, no face edits, no fake events.
"""
from __future__ import annotations
import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageOps, ImageStat
from production import brand as B
from production import visuals

W, H = 1280, 720


def _photo(query: str):
    got = visuals.commons_image(query) or visuals.pexels_image(query, "landscape")
    return got


def _headline(img, text: str, box, accent_word: int = -1, start: int = 150):
    d = ImageDraw.Draw(img)
    x0, y0, x1, y1 = box
    words = text.upper().split()
    f, lines, lh = B.fit_text(d, " ".join(words), B.DISPLAY, x1 - x0, y1 - y0, start, 60, 1.0)
    y = y0 + (y1 - y0 - lh * len(lines)) // 2
    acc = words[accent_word] if words else ""
    for l in lines:
        x = x0
        for w in l.split():
            col = B.GOLD if w == acc else B.WHITE
            B.shadow_text(img, (x, y), w, f, fill=col, offset=5, blur=8, stroke=4, stroke_fill=B.BLACK)
            x += d.textlength(w + " ", font=f)
        y += lh


def concept_hero(text: str, photo: dict | None) -> Image.Image:
    img = B.gradient(W, H)
    if photo:
        src = ImageOps.exif_transpose(Image.open(photo["path"])).convert("RGB")
        ph = ImageOps.fit(src, (560, 640), centering=(0.5, 0.3))
        ph = ImageOps.autocontrast(ph, cutoff=1)
        frame = Image.new("RGB", (ph.width + 16, ph.height + 16), B.RED)
        frame.paste(ph, (8, 8))
        img.paste(frame, (W - frame.width - 30, (H - frame.height) // 2))
    else:
        mark = B.logo_mark(420)
        img.paste(mark, (W - 470, (H - 420) // 2), mark)
    img = B.vignette(img, 0.35)
    _headline(img, text, (50, 60, 700, H - 60))
    ImageDraw.Draw(img).rectangle([50, H - 70, 330, H - 58], fill=B.RED)
    return img


def concept_receipt(text: str, photo: dict | None) -> Image.Image:
    if photo:
        src = ImageOps.exif_transpose(Image.open(photo["path"])).convert("RGB")
        img = ImageOps.fit(src, (W, H), centering=(0.5, 0.3))
        img = Image.blend(img, Image.new("RGB", (W, H), B.CHARCOAL), 0.35)
    else:
        img = B.gradient(W, H)
    img = B.vignette(img, 0.5)
    # receipt strip with zig-zag edges
    strip = Image.new("RGBA", (W, 300), (0, 0, 0, 0))
    d = ImageDraw.Draw(strip)
    pts = [(0, 18)]
    for i in range(0, W + 40, 40):
        pts.append((i, 0 if (i // 40) % 2 else 18))
    for i in range(W, -40, -40):
        pts.append((i, 282 if (i // 40) % 2 else 300))
    d.polygon(pts, fill=B.WHITE + (255,))
    strip = strip.rotate(-4, expand=True, resample=Image.BICUBIC)
    sh = strip.filter(ImageFilter.GaussianBlur(10))
    img.paste((0, 0, 0), (10, 300 + 12), sh.split()[3].point(lambda v: v * 0.6))
    img.paste(strip, (0, 300 - (strip.height - 300) // 2), strip)
    t = Image.new("RGBA", (W, 300), (0, 0, 0, 0))
    td = ImageDraw.Draw(t)
    f, lines, lh = B.fit_text(td, text.upper(), B.DISPLAY, W - 160, 250, 140, 60, 1.0)
    y = (300 - lh * len(lines)) // 2
    for l in lines:
        td.text(((W - td.textlength(l, font=f)) / 2, y), l, font=f, fill=B.CHARCOAL)
        y += lh
    t = t.rotate(-4, expand=True, resample=Image.BICUBIC)
    img.paste(t, (0, 300 - (t.height - 300) // 2), t)
    B.chip(img, (40, 40), "RECEIPTS KE SAATH", B.font(B.NUMERIC, 46), bg=B.RED)
    return img


def concept_type(text: str, photo: dict | None) -> Image.Image:
    img = B.gradient(W, H, top=(46, 20, 28), bottom=B.CHARCOAL)
    d = ImageDraw.Draw(img)
    d.polygon([(0, 0), (520, 0), (380, H), (0, H)], fill=B.RED)
    if photo:
        src = ImageOps.exif_transpose(Image.open(photo["path"])).convert("RGB")
        ph = ImageOps.fit(src, (440, 560), centering=(0.5, 0.3))
        mask = Image.new("L", ph.size, 0)
        ImageDraw.Draw(mask).ellipse([0, 0, 440, 560], fill=255)
        img.paste(ph, (60, 80), mask.filter(ImageFilter.GaussianBlur(2)))
        box = (540, 80, W - 40, H - 80)
    else:
        box = (440, 80, W - 40, H - 80)
    _headline(img, text, box, accent_word=0, start=170)
    return B.vignette(img, 0.3)


def score(img: Image.Image, text: str, has_photo: bool) -> dict:
    """Heuristic quality score 0-10: contrast, small-size legibility, word count, subject presence."""
    g = img.convert("L")
    contrast = min(1.0, ImageStat.Stat(g).stddev[0] / 70)
    tiny = g.resize((168, 94))  # mobile suggested-video size
    legibility = min(1.0, ImageStat.Stat(tiny.filter(ImageFilter.FIND_EDGES)).mean[0] / 40)
    n = len(text.split())
    words_ok = 1.0 if 2 <= n <= 4 else 0.5
    s = 10 * (0.35 * contrast + 0.3 * legibility + 0.2 * words_ok + 0.15 * (1.0 if has_photo else 0.4))
    return {"score": round(s, 2), "contrast": round(contrast, 2), "legibility": round(legibility, 2), "words": n}


def make(texts: list[str], photo_query: str, out_dir: Path, video_id=None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    photo = _photo(photo_query) if photo_query else None
    if photo:
        visuals.record_asset(video_id, Path(photo["path"]), "image", "commons" if "commons" in str(photo["path"]) else "pexels",
                             photo["license"], photo["url"], photo["author"], photo["attribution"])
    texts = (texts + texts * 3)[:3]
    results = []
    for (name, fn), text in zip((("A_hero", concept_hero), ("B_receipt", concept_receipt), ("C_type", concept_type)), texts):
        img = fn(text, photo)
        p = out_dir / f"thumb_{name}.jpg"
        img.convert("RGB").save(p, quality=92)
        if p.stat().st_size > 2_000_000:  # YouTube limit 2MB
            img.convert("RGB").save(p, quality=80)
        results.append({"concept": name, "text": text, "path": str(p), **score(img, text, photo is not None)})
    best = max(results, key=lambda r: r["score"])
    meta = {"concepts": results, "selected": best["path"], "photo_attribution": photo["attribution"] if photo else None}
    (out_dir / "thumbnails.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    return meta
