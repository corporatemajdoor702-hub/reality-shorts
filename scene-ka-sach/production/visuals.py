"""Scene visual generation & sourcing with licence tracking.

Generated cards are original works (licence 'original'). External images come only from
licensed sources (Wikimedia Commons with its stated licence, Pexels under the Pexels License)
and are recorded in the `assets` table. Unknown licence => usage_ok=0 => publishing gate holds the video.
"""
from __future__ import annotations
import hashlib
import io
import re
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageOps
from core.config import ROOT, env, settings
from core.http import request
from core.log import get
from database import db
from production import brand as B

log = get("visuals")
LIB = ROOT / "assets" / "library"
OK_LICENSES = re.compile(r"^(cc0|public domain|pd|cc by(-sa)? ?\d(\.\d)?|cc-by(-sa)?-\d(\.\d)?|pexels license|pixabay content license)", re.I)


def record_asset(video_id, path: Path, kind: str, origin: str, license: str, source_url: str = "",
                 author: str = "", attribution: str = "") -> None:
    ok = 1 if (origin in ("generated", "brand", "music_generated") or OK_LICENSES.match(license or "")) else 0
    if origin == "youtube_excerpt":  # owner-accepted fair-dealing excerpts: allowed only while the switch is on
        from production import excerpts
        ok = 1 if excerpts.enabled() else 0
    db.ex("INSERT INTO assets(video_id,path,kind,origin,source_url,author,license,attribution,usage_ok) VALUES(?,?,?,?,?,?,?,?,?)",
          (video_id, str(path), kind, origin, source_url, author, license, attribution, ok))


# ---------------------------------------------------------------- sourcing
def commons_image(query: str) -> dict | None:
    """Search Wikimedia Commons for a freely-licensed photo. Returns {path, license, author, url, attribution}."""
    if env("SSK_OFFLINE") == "1" or settings()["providers"]["images"] != "commons":
        return None
    try:
        r = request("GET", "https://commons.wikimedia.org/w/api.php", retries=1, timeout=20,
                    headers={"User-Agent": "SceneKaSachBot/1.0 (content pipeline)"}, params={
                        "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
                        "gsrsearch": f"{query} filetype:bitmap", "gsrlimit": 8, "prop": "imageinfo",
                        "iiprop": "url|extmetadata|size", "iiurlwidth": 2400})
        pages = sorted((r.json().get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
        for p in pages:
            ii = (p.get("imageinfo") or [{}])[0]
            md = ii.get("extmetadata", {})
            lic = re.sub("<[^>]+>", "", md.get("LicenseShortName", {}).get("value", ""))
            if not OK_LICENSES.match(lic) or ii.get("width", 0) < 800:
                continue
            author = re.sub("<[^>]+>", "", md.get("Artist", {}).get("value", "unknown")).strip()
            img = request("GET", ii.get("thumburl") or ii["url"], retries=1, timeout=60,
                          headers={"User-Agent": "SceneKaSachBot/1.0"})
            if not img.ok:
                continue
            LIB.mkdir(parents=True, exist_ok=True)
            fp = LIB / f"commons_{hashlib.md5(ii['url'].encode()).hexdigest()[:12]}.jpg"
            Image.open(io.BytesIO(img.content)).convert("RGB").save(fp, quality=92)
            return {"path": fp, "license": lic, "author": author, "url": ii.get("descriptionurl", ii["url"]),
                    "attribution": f"{p['title'].replace('File:', '')} by {author}, {lic}, via Wikimedia Commons"}
    except Exception as e:
        log.warning("commons search failed for %r: %s", query, e)
    return None


def pexels_image(query: str, orientation: str) -> dict | None:
    key = env("PEXELS_API_KEY")
    if not key or env("SSK_OFFLINE") == "1":
        return None
    try:
        r = request("GET", "https://api.pexels.com/v1/search", retries=1, headers={"Authorization": key},
                    params={"query": query, "orientation": orientation, "per_page": 5, "size": "large"})
        for ph in r.json().get("photos", []):
            img = request("GET", ph["src"]["large2x"], retries=1, timeout=60)
            if not img.ok:
                continue
            LIB.mkdir(parents=True, exist_ok=True)
            fp = LIB / f"pexels_{ph['id']}.jpg"
            fp.write_bytes(img.content)
            return {"path": fp, "license": "Pexels License", "author": ph.get("photographer", ""), "url": ph["url"],
                    "attribution": f"Photo by {ph.get('photographer')} on Pexels"}
    except Exception as e:
        log.warning("pexels search failed for %r: %s", query, e)
    return None


def commons_video(query: str, min_seconds: float = 4.0) -> dict | None:
    """Freely-licensed video clip from Wikimedia Commons (no API key). Uses a 480-1080p transcode."""
    if env("SSK_OFFLINE") == "1" or not query:
        return None
    ua = {"User-Agent": "SceneKaSachBot/1.0 (content pipeline)"}
    try:
        r = request("GET", "https://commons.wikimedia.org/w/api.php", retries=1, timeout=20, headers=ua, params={
            "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
            "gsrsearch": f"{query} filetype:video", "gsrlimit": 10, "prop": "videoinfo",
            "viprop": "url|extmetadata|size|derivatives"})
        pages = sorted((r.json().get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
        for p in pages:
            vi = (p.get("videoinfo") or [{}])[0]
            md = vi.get("extmetadata", {})
            lic = re.sub("<[^>]+>", "", md.get("LicenseShortName", {}).get("value", ""))
            if not OK_LICENSES.match(lic) or float(vi.get("duration") or 0) < min_seconds:
                continue
            ders = [d for d in vi.get("derivatives", []) if "video" in d.get("type", "") and 480 <= int(d.get("height") or 0) <= 1080]
            ders.sort(key=lambda d: (-int(d.get("height") or 0), "vp9" not in d.get("type", "")))
            src = ders[0]["src"] if ders else (vi.get("url") if int(vi.get("height") or 0) >= 480 else None)
            if not src:
                continue
            fp = LIB / f"commons_v{hashlib.md5(src.encode()).hexdigest()[:12]}{Path(src.split('?')[0]).suffix or '.webm'}"
            if not fp.exists():
                dl = request("GET", src, retries=1, timeout=180, headers=ua)
                if not dl.ok or len(dl.content) < 50_000 or len(dl.content) > 150_000_000:
                    continue
                LIB.mkdir(parents=True, exist_ok=True)
                fp.write_bytes(dl.content)
            author = re.sub("<[^>]+>", "", md.get("Artist", {}).get("value", "unknown")).strip()[:80]
            return {"path": fp, "license": lic, "author": author, "url": vi.get("descriptionurl", src), "video": True,
                    "attribution": f"{p['title'].replace('File:', '')} by {author}, {lic}, via Wikimedia Commons"}
    except Exception as e:
        log.warning("commons video search failed for %r: %s", query, e)
    return None


def pixabay_video(query: str, orientation: str, min_seconds: float = 4.0) -> dict | None:
    """Stock b-roll from Pixabay (Pixabay Content License: free for commercial use incl. YouTube; we credit anyway)."""
    key = env("PIXABAY_API_KEY")
    if not key or env("SSK_OFFLINE") == "1" or not query:
        return None
    try:
        r = request("GET", "https://pixabay.com/api/videos/", retries=1,
                    params={"key": key, "q": query[:100], "per_page": 10, "safesearch": "true"})
        hits = r.json().get("hits", [])
        vertical = orientation == "portrait"
        # prefer clips whose orientation matches the format; then any (cover-crop handles the rest)
        hits.sort(key=lambda h: (((h["videos"].get("large") or {}).get("height", 0) >
                                  (h["videos"].get("large") or {}).get("width", 1)) != vertical))
        for h in hits:
            if h.get("duration", 0) < min_seconds:
                continue
            f = next((h["videos"][q] for q in ("large", "medium") if (h["videos"].get(q) or {}).get("url")), None)
            if not f:
                continue
            fp = LIB / f"pixabay_v{h['id']}_{f.get('width')}x{f.get('height')}.mp4"
            if not fp.exists():
                dl = request("GET", f["url"], retries=1, timeout=120)
                if not dl.ok or len(dl.content) < 50_000:
                    continue
                LIB.mkdir(parents=True, exist_ok=True)
                fp.write_bytes(dl.content)
            who = h.get("user", "")
            return {"path": fp, "license": "Pixabay Content License", "author": who, "url": h.get("pageURL", ""),
                    "attribution": f"Video by {who} on Pixabay", "video": True}
    except Exception as e:
        log.warning("pixabay video search failed for %r: %s", query, e)
    return None


def settings_video_broll() -> bool:
    from core.config import settings
    return bool(settings().get("visuals", {}).get("video_broll", True))


def pexels_video(query: str, orientation: str, min_seconds: float = 4.0) -> dict | None:
    """Licensed stock b-roll clip (Pexels License: free to use, no attribution required — we credit anyway)."""
    key = env("PEXELS_API_KEY")
    if not key or env("SSK_OFFLINE") == "1" or not query:
        return None
    try:
        r = request("GET", "https://api.pexels.com/videos/search", retries=1, headers={"Authorization": key},
                    params={"query": query, "orientation": orientation, "per_page": 8, "size": "medium"})
        for v in r.json().get("videos", []):
            if v.get("duration", 0) < min_seconds:
                continue
            files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("width")]
            short_side = lambda f: min(f["width"], f["height"])
            good = sorted((f for f in files if short_side(f) >= 1080), key=short_side) or \
                sorted(files, key=short_side, reverse=True)
            if not good:
                continue
            fp = LIB / f"pexels_v{v['id']}_{good[0]['width']}x{good[0]['height']}.mp4"
            if not fp.exists():
                dl = request("GET", good[0]["link"], retries=1, timeout=120)
                if not dl.ok or len(dl.content) < 50_000:
                    continue
                LIB.mkdir(parents=True, exist_ok=True)
                fp.write_bytes(dl.content)
            who = (v.get("user") or {}).get("name", "")
            return {"path": fp, "license": "Pexels License", "author": who, "url": v.get("url", ""),
                    "attribution": f"Video by {who} on Pexels", "video": True}
    except Exception as e:
        log.warning("pexels video search failed for %r: %s", query, e)
    return None


# ---------------------------------------------------------------- cards
class Canvas:
    def __init__(self, w: int, h: int, seed: int):
        self.w, self.h, self.seed = w, h, seed
        self.vertical = h > w
        self.s = min(w, h) / 1080  # scale unit
        self.safe = int(w * 0.12)  # camera moves can crop up to ~11% of the oversized width on one side
        self.img = B.grain(B.gradient(w, h), seed=seed)
        self.d = ImageDraw.Draw(self.img)

    def px(self, v: float) -> int:
        return int(v * self.s)

    def finish(self, kicker: str | None = None) -> Image.Image:
        img = self.img
        if self.vertical:  # lift card content above the Shorts caption band (~66% height) and YouTube UI
            base = B.grain(B.gradient(self.w, self.h), seed=self.seed)
            base.paste(img.crop((0, int(self.h * 0.1), self.w, self.h)), (0, 0))
            img = base
        img = B.vignette(img, 0.45)
        if kicker:  # inside the camera-safe area (canvas is oversized 12% for moves)
            B.chip(img, (int(self.w * 0.09), int(self.h * (0.16 if self.vertical else 0.11))), kicker.upper(),
                   B.font(B.NUMERIC, self.px(50)), bg=B.RED)
        return img


def card_title(c: Canvas, text: str, sub: str = ""):
    m = c.safe
    f, lines, lh = B.fit_text(c.d, text.upper(), B.DISPLAY, c.w - 2 * m, int(c.h * 0.45), c.px(150), c.px(48))
    y = (c.h - lh * len(lines)) // 2 - c.px(40)
    for i, l in enumerate(lines):
        x = (c.w - c.d.textlength(l, font=f)) // 2
        B.shadow_text(c.img, (x, y + i * lh), l, f, fill=B.WHITE if i else B.WHITE)
    bb = c.d.textbbox((0, y + (len(lines) - 1) * lh), lines[-1], font=f)
    y2 = bb[3] + c.px(36)
    c.d.rectangle([(c.w - c.px(260)) // 2, y2, (c.w + c.px(260)) // 2, y2 + c.px(10)], fill=B.RED)
    if sub:
        fs = B.font(B.BODY_SEMI, c.px(46))
        for i, l in enumerate(B.wrap(c.d, sub, fs, c.w - 2 * m)[:2]):
            c.d.text(((c.w - c.d.textlength(l, font=fs)) // 2, y2 + c.px(40) + i * c.px(56)), l, font=fs, fill=B.GOLD)


def card_text_reveal(c: Canvas, text: str):
    m = c.safe + c.px(40)
    f, lines, lh = B.fit_text(c.d, text, B.BODY_BOLD, c.w - 2 * m, int(c.h * 0.5), c.px(96), c.px(40), 1.15)
    y = (c.h - lh * len(lines)) // 2
    c.d.rectangle([m - c.px(40), y, m - c.px(28), y + lh * len(lines)], fill=B.GOLD)
    for i, l in enumerate(lines):
        B.shadow_text(c.img, (m, y + i * lh), l, f, fill=B.WHITE)


def card_quote(c: Canvas, text: str, who: str):
    m = c.safe + c.px(40)
    c.d.text((m - c.px(30), c.h * 0.18), "“", font=B.font(B.DISPLAY, c.px(260)), fill=B.RED)
    f, lines, lh = B.fit_text(c.d, text, B.BODY_SEMI, c.w - 2 * m, int(c.h * 0.42), c.px(76), c.px(36), 1.2)
    y = int(c.h * 0.34)
    for i, l in enumerate(lines):
        c.d.text((m, y + i * lh), l, font=f, fill=B.WHITE)
    yb = y + lh * len(lines) + c.px(40)
    c.d.rectangle([m, yb, m + c.px(80), yb + c.px(6)], fill=B.GOLD)
    c.d.text((m, yb + c.px(24)), f"— {who}", font=B.font(B.BODY_BOLD, c.px(44)), fill=B.GOLD)


def card_stat(c: Canvas, number: str, label: str):
    size = c.px(300)
    while c.d.textlength(number, font=B.font(B.NUMERIC, size)) > c.w - 2 * c.safe and size > c.px(120):
        size -= c.px(20)
    f = B.font(B.NUMERIC, size)
    tw = c.d.textlength(number, font=f)
    y = c.h * 0.26
    B.shadow_text(c.img, ((c.w - tw) // 2, y), number, f, fill=B.GOLD)
    fl, lines, lh = B.fit_text(c.d, label, B.BODY_SEMI, c.w - 2 * c.safe, c.px(200), c.px(60), c.px(30))
    for i, l in enumerate(lines):
        c.d.text(((c.w - c.d.textlength(l, font=fl)) // 2, y + c.px(330) + i * lh), l, font=fl, fill=B.WHITE)


def _timeline_item(it) -> dict:
    """Model output varies: {"date","event"}, {"year","label"}, or plain "2019: event" strings."""
    if isinstance(it, dict):
        return {"date": str(it.get("date") or it.get("year") or it.get("when") or ""),
                "event": str(it.get("event") or it.get("label") or it.get("text") or it.get("what") or "")}
    t = str(it)
    for sep in (": ", " - ", " — ", " – "):
        if sep in t:
            d, e = t.split(sep, 1)
            if len(d) <= 16:
                return {"date": d.strip(), "event": e.strip()}
    return {"date": "", "event": t}


def card_timeline(c: Canvas, items: list, highlight: int = -1):
    items = [_timeline_item(i) for i in (items or [])][:6] or [{"date": "—", "event": ""}]
    n = len(items)
    if not c.vertical:
        y = c.h // 2
        x0, x1 = int(c.w * 0.14), int(c.w * 0.86)
        c.d.line([x0, y, x1, y], fill=B.WHITE, width=c.px(6))
        for i, it in enumerate(items):
            x = x0 + (x1 - x0) * (i / max(1, n - 1)) if n > 1 else (x0 + x1) // 2
            hot = i == (highlight if highlight >= 0 else n - 1)
            r = c.px(22 if hot else 15)
            c.d.ellipse([x - r, y - r, x + r, y + r], fill=B.RED if hot else B.GOLD)
            fd = B.font(B.NUMERIC, c.px(64))
            ds = str(it.get("date", ""))
            c.d.text((x - c.d.textlength(ds, font=fd) / 2, y - c.px(120)), ds, font=fd, fill=B.GOLD if not hot else B.WHITE)
            fe = B.font(B.BODY_SEMI, c.px(40))
            for j, l in enumerate(B.wrap(c.d, str(it.get("event", "")), fe, int((x1 - x0) / max(1, n) * 0.95))[:4]):
                c.d.text((x - c.d.textlength(l, font=fe) / 2, y + c.px(44) + j * c.px(46)), l, font=fe, fill=B.WHITE)
    else:
        x = c.safe + c.px(30)
        y0, y1 = int(c.h * 0.22), int(c.h * 0.82)
        c.d.line([x, y0, x, y1], fill=B.WHITE, width=c.px(6))
        for i, it in enumerate(items):
            y = y0 + (y1 - y0) * (i / max(1, n - 1)) if n > 1 else (y0 + y1) // 2
            hot = i == (highlight if highlight >= 0 else n - 1)
            r = c.px(22 if hot else 15)
            c.d.ellipse([x - r, y - r, x + r, y + r], fill=B.RED if hot else B.GOLD)
            c.d.text((x + c.px(50), y - c.px(50)), str(it.get("date", "")), font=B.font(B.NUMERIC, c.px(64)), fill=B.GOLD)
            fe = B.font(B.BODY_SEMI, c.px(38))
            for j, l in enumerate(B.wrap(c.d, str(it.get("event", "")), fe, c.w - x - c.px(120))[:2]):
                c.d.text((x + c.px(50), y + c.px(20) + j * c.px(44)), l, font=fe, fill=B.WHITE)


def card_map(c: Canvas, place: str):
    # stylised location card: lat/long grid + pin (original graphic, no map tiles)
    step = c.px(90)
    for x in range(0, c.w, step):
        c.d.line([x, 0, x, c.h], fill=(40, 46, 62), width=1)
    for y in range(0, c.h, step):
        c.d.line([0, y, c.w, y], fill=(40, 46, 62), width=1)
    cx, cy = c.w // 2, int(c.h * 0.45)
    for r, a in ((c.px(180), 40), (c.px(110), 80)):
        ring = Image.new("RGBA", c.img.size, (0, 0, 0, 0))
        ImageDraw.Draw(ring).ellipse([cx - r, cy - r, cx + r, cy + r], outline=B.RED + (a * 2,), width=c.px(4))
        c.img.paste(ring, (0, 0), ring)
    c.d.ellipse([cx - c.px(24), cy - c.px(24), cx + c.px(24), cy + c.px(24)], fill=B.RED)
    f = B.font(B.DISPLAY, c.px(110))
    t = place.upper()
    B.shadow_text(c.img, ((c.w - c.d.textlength(t, font=f)) // 2, cy + c.px(220)), t, f)


def card_split(c: Canvas, left: str, right: str):
    mid = c.w // 2 if not c.vertical else c.h // 2
    if not c.vertical:
        c.d.rectangle([mid - c.px(3), int(c.h * 0.22), mid + c.px(3), int(c.h * 0.72)], fill=B.GOLD)
        boxes = [(c.safe, mid - c.px(60)), (mid + c.px(60), c.w - c.safe)]
        for (x0, x1), txt, col in zip(boxes, (left, right), (B.WHITE, B.GOLD)):
            f, lines, lh = B.fit_text(c.d, txt, B.BODY_BOLD, x1 - x0, int(c.h * 0.6), c.px(80), c.px(34))
            y = (c.h - lh * len(lines)) // 2
            for i, l in enumerate(lines):
                c.d.text((x0 + (x1 - x0 - c.d.textlength(l, font=f)) / 2, y + i * lh), l, font=f, fill=col)
    else:
        c.d.rectangle([c.px(120), mid - c.px(3), c.w - c.px(120), mid + c.px(3)], fill=B.GOLD)
        for (y0, y1), txt, col in zip(((c.px(300), mid - c.px(60)), (mid + c.px(60), c.h - c.px(300))), (left, right), (B.WHITE, B.GOLD)):
            f, lines, lh = B.fit_text(c.d, txt, B.BODY_BOLD, c.w - 2 * c.safe, y1 - y0, c.px(90), c.px(36))
            y = y0 + (y1 - y0 - lh * len(lines)) // 2
            for i, l in enumerate(lines):
                c.d.text(((c.w - c.d.textlength(l, font=f)) / 2, y + i * lh), l, font=f, fill=col)


def photo_frame(c: Canvas, photo: Path, caption: str, credit: str):
    """Licensed photo composited documentary-style: blurred fill + framed photo + caption + credit."""
    src = ImageOps.exif_transpose(Image.open(photo)).convert("RGB")
    bg = ImageOps.fit(src, (c.w, c.h)).filter(ImageFilter.GaussianBlur(c.px(40)))
    bg = Image.blend(bg, Image.new("RGB", bg.size, B.CHARCOAL), 0.55)
    c.img.paste(bg)
    maxw, maxh = int(c.w * (0.86 if c.vertical else 0.62)), int(c.h * (0.55 if c.vertical else 0.74))
    ph = ImageOps.contain(src, (maxw, maxh))
    x, y = (c.w - ph.width) // 2, (c.h - ph.height) // 2 - c.px(20)
    sh = Image.new("RGBA", c.img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rectangle([x + 14, y + 18, x + ph.width + 14, y + ph.height + 18], fill=(0, 0, 0, 170))
    sh = sh.filter(ImageFilter.GaussianBlur(14))
    c.img.paste(sh, (0, 0), sh)
    c.d.rectangle([x - 8, y - 8, x + ph.width + 8, y + ph.height + 8], fill=B.WHITE)
    c.img.paste(ph, (x, y))
    if caption:
        B.chip(c.img, (x, y + ph.height + c.px(24)), caption, B.font(B.BODY_BOLD, c.px(40)), bg=B.CHARCOAL, fg=B.WHITE)
    fc = B.font(B.BODY, c.px(22))
    c.d.text((c.px(30), c.h - c.px(44)), credit[:150], font=fc, fill=(200, 196, 188))


def documentary_bg(c: Canvas, text: str):
    rnd = __import__("random").Random(c.seed)
    for _ in range(14):  # soft light leaks
        x, y, r = rnd.randint(0, c.w), rnd.randint(0, c.h), rnd.randint(c.px(150), c.px(520))
        col = rnd.choice([B.RED, B.GOLD, B.CHARCOAL_2])
        blob = Image.new("RGBA", c.img.size, (0, 0, 0, 0))
        ImageDraw.Draw(blob).ellipse([x - r, y - r, x + r, y + r], fill=col + (38,))
        blob = blob.filter(ImageFilter.GaussianBlur(c.px(120)))
        c.img.paste(blob, (0, 0), blob)
    if text:
        f, lines, lh = B.fit_text(c.d, text.upper(), B.DISPLAY, c.w - 2 * c.safe, int(c.h * 0.4), c.px(120), c.px(48))
        y = (c.h - lh * len(lines)) // 2
        for i, l in enumerate(lines):
            B.shadow_text(c.img, ((c.w - c.d.textlength(l, font=f)) // 2, y + i * lh), l, f)


def render_scene(scene: dict, w: int, h: int, out: Path, video_id=None, context: dict | None = None) -> dict:
    """Render a scene's visual to PNG. Returns {path, origin, license}. Oversized by 12% for camera moves."""
    W, H = int(w * 1.12), int(h * 1.12)
    v = scene.get("visual") or {}
    vt = v.get("type", "documentary_bg")
    c = Canvas(W, H, seed=scene.get("n", 0) * 7919)
    text = v.get("text") or scene.get("on_screen_text") or ""
    origin, lic, extra = "generated", "original", {}
    if vt == "clip":  # real excerpt is placed by the renderer; this is the fallback if none can be fetched
        vt = "stock"
    if vt == "stock" and settings_video_broll():
        o = "portrait" if h > w else "landscape"
        q = v.get("query", "")
        clip = pexels_video(q, o) or pixabay_video(q, o) or commons_video(q)
        if clip:
            src = next((s for s in ("pixabay", "pexels", "commons") if s in clip["path"].name), "stock")
            record_asset(video_id, clip["path"], "video", src, clip["license"], clip["url"], clip["author"],
                         clip["attribution"])
            return {"path": str(clip["path"]), "origin": src, "license": clip["license"],
                    "attribution": clip["attribution"], "video": True}
    if vt in ("photo", "stock"):
        got = commons_image(v.get("query", "")) if vt == "photo" else None
        got = got or pexels_image(v.get("query", ""), "portrait" if h > w else "landscape")
        if got:
            photo_frame(c, got["path"], "", got["attribution"])  # headline is animated on top by the renderer
            origin = "commons" if "commons" in str(got["path"]) else "pexels"
            lic, extra = got["license"], got
        else:
            documentary_bg(c, text or v.get("query", ""))
    elif vt not in ("title_card", "text_reveal", "quote_card", "stat_card", "timeline", "map", "split_compare"):
        documentary_bg(c, text)
    else:
        try:
            _card(c, vt, v, text, scene, context)
        except Exception as e:  # a malformed visual spec must never kill a render: fall back to a plain card
            log.warning("scene %s %s card failed (%s) — using text card", scene.get("n"), vt, e)
            c = Canvas(W, H, seed=scene.get("n", 0) * 7919)
            card_text_reveal(c, text or scene["narration"][:120])
    kicker = scene.get("on_screen_text") if vt not in ("title_card", "photo", "stock", "text_reveal") else None
    img = c.finish(kicker)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, quality=95)
    record_asset(video_id, out, "image", origin, lic, extra.get("url", ""), extra.get("author", ""), extra.get("attribution", ""))
    return {"path": str(out), "origin": origin, "license": lic, "attribution": extra.get("attribution", "")}


def _card(c, vt, v, text, scene, context):
    if vt == "title_card":
        card_title(c, text, v.get("sub", ""))
    elif vt == "text_reveal":
        card_text_reveal(c, text or scene["narration"][:120])
    elif vt == "quote_card":
        card_quote(c, v.get("text", ""), v.get("who") or v.get("query", ""))
    elif vt == "stat_card":
        card_stat(c, str(v.get("number") or (v.get("items") or [text])[0]), str(v.get("label") or text))
    elif vt == "timeline":
        card_timeline(c, v.get("items") or (context or {}).get("timeline", []))
    elif vt == "map":
        card_map(c, v.get("text") or v.get("query", ""))
    elif vt == "split_compare":
        items = v.get("items") or [text, ""]
        card_split(c, str(items[0]), str(items[1] if len(items) > 1 else ""))



# ---------------------------------------------------------------- excerpt frame (credited YouTube clips)
def excerpt_box(w: int, h: int) -> tuple[int, int, int, int]:
    """(x, y, width, height) of the clip window. Shorts: upper card, captions sit below it (y = 0.66 H)."""
    if h > w:
        bw, bh = int(w * 0.9) // 2 * 2, int(h * 0.55) // 2 * 2
        return (w - bw) // 2, int(h * 0.075), bw, bh
    bw, bh = int(w * 0.75) // 2 * 2, int(h * 0.75) // 2 * 2
    return (w - bw) // 2, int(h * 0.055), bw, bh


def excerpt_frame(w: int, h: int, credit: str, out: Path) -> Path:
    """Warm-white page with a transparent rounded window (the clip shows through), white rim and the credit."""
    x, y, bw, bh = excerpt_box(w, h)
    s = min(w, h) / 1080
    r, rim = int(36 * s), max(4, int(10 * s))
    img = Image.new("RGBA", (w, h), B.WHITE + (255,))
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle([x - rim, y - rim + int(10 * s), x + bw + rim, y + bh + rim + int(10 * s)],
                                             radius=r + rim, fill=(0, 0, 0, 70))
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(int(18 * s))))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([x - rim, y - rim, x + bw + rim, y + bh + rim], radius=r + rim, fill=(255, 255, 255, 255))
    hole = Image.new("L", (w, h), 0)
    ImageDraw.Draw(hole).rounded_rectangle([x, y, x + bw, y + bh], radius=r, fill=255)
    img.putalpha(Image.composite(Image.new("L", (w, h), 0), img.getchannel("A"), hole))  # window = transparent
    f = B.font(B.BODY_SEMI, int(30 * s))
    tw = d.textlength(credit, font=f)
    d.text((x + bw - tw, y + bh + rim + int(14 * s)), credit, font=f, fill=(120, 116, 110, 255))
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out
