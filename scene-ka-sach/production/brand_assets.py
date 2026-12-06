"""Generate the SCENE KA SACH brand kit: logo, profile image, banner, watermark, intro & outro stings.
Run:  python -m production.brand_assets"""
from __future__ import annotations
import json
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw
from core.config import ROOT
from production import audio_lib
from production import brand as B

OUT = ROOT / "assets" / "brand"


def wordmark(w: int, h: int, stacked: bool = False, bg=B.CHARCOAL) -> Image.Image:
    img = B.grain(B.gradient(w, h, top=B.CHARCOAL_2, bottom=bg), seed=3)
    d = ImageDraw.Draw(img)
    s = h / 1080
    mark = B.logo_mark(int(360 * s))
    if stacked:
        img.paste(mark, ((w - mark.width) // 2, int(h * 0.12)), mark)
        f = B.font(B.DISPLAY, int(210 * s))
        for i, t in enumerate(["SCENE KA", "SACH"]):
            tw = d.textlength(t, font=f)
            B.shadow_text(img, ((w - tw) / 2, int(h * 0.12) + mark.height + int(30 * s) + i * int(220 * s)), t, f,
                          fill=B.WHITE if i == 0 else B.RED)
    return img


def logo(size: int = 2048) -> Image.Image:
    """Primary logo: mark + stacked wordmark, transparent background."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    mark = B.logo_mark(int(size * 0.34))
    img.paste(mark, ((size - mark.width) // 2, int(size * 0.05)), mark)
    f = B.font(B.DISPLAY, int(size * 0.2))
    y = int(size * 0.05) + mark.height + int(size * 0.02)
    for t, col in (("SCENE KA", B.WHITE), ("SACH", B.RED)):
        tw = d.textlength(t, font=f)
        d.text(((size - tw) / 2, y), t, font=f, fill=col, stroke_width=int(size * 0.006), stroke_fill=B.CHARCOAL)
        y += int(size * 0.21)
    ft = B.font(B.BODY_SEMI, int(size * 0.035))
    tag = "Fame ke peeche ki story. Receipts ke saath."
    d.text(((size - d.textlength(tag, font=ft)) / 2, y + int(size * 0.075)), tag, font=ft, fill=B.GOLD)
    return img


def profile(size: int = 800) -> Image.Image:
    img = Image.new("RGB", (size, size), B.CHARCOAL)
    mark = B.logo_mark(int(size * 0.72))
    img.paste(mark, ((size - mark.width) // 2, (size - mark.height) // 2), mark)
    return img


def banner() -> Image.Image:
    """2560x1440; all key content inside the 1546x423 centre safe area (visible on all devices)."""
    W, H = 2560, 1440
    img = B.grain(B.gradient(W, H), seed=11)
    d = ImageDraw.Draw(img)
    # film-strip / receipt motif across full width (decorative, may be cropped)
    for x in range(0, W, 80):
        d.rectangle([x, 470, x + 46, 500], fill=B.CHARCOAL_2)
        d.rectangle([x, 940, x + 46, 970], fill=B.CHARCOAL_2)
    d.rectangle([0, 500, W, 506], fill=B.RED)
    d.rectangle([0, 934, W, 940], fill=B.GOLD)
    sx, sy, sw, sh = (W - 1546) // 2, (H - 423) // 2, 1546, 423
    mark = B.logo_mark(300)
    img.paste(mark, (sx + 20, sy + (sh - 300) // 2), mark)
    f = B.font(B.DISPLAY, 150)
    B.shadow_text(img, (sx + 370, sy + 40), "SCENE KA", f, fill=B.WHITE)
    tw = d.textlength("SCENE KA ", font=f)
    B.shadow_text(img, (sx + 370 + tw, sy + 40), "SACH", f, fill=B.RED)
    ft = B.font(B.BODY_SEMI, 52)
    d.text((sx + 374, sy + 230), "Fame ke peeche ki story. Receipts ke saath.", font=ft, fill=B.GOLD)
    fs = B.font(B.NUMERIC, 46)
    d.text((sx + 374, sy + 310), "NAYI LONG STORY: HAR MANGALVAAR  •  SHORTS: SOM / BUDH / SHUKR / SHANI", font=fs, fill=B.WHITE)
    return img


def _ff_frames(frames, out: Path, fps: int, audio: list[str], dur: float) -> None:
    p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "1920x1080",
                          "-r", str(fps), "-i", "-", *audio, "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                          "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                          "-t", f"{dur}", "-shortest", str(out)], stdin=subprocess.PIPE)
    for fr in frames:
        p.stdin.write(fr.tobytes())
    p.stdin.close()
    if p.wait() != 0:
        raise RuntimeError(f"bookend render failed: {out}")


def ease(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def intro(fps: int = 30, dur: float = 4.0) -> Path:
    W, H = 1920, 1080
    base = B.grain(B.gradient(W, H), seed=5)
    mark = B.logo_mark(300)
    f = B.font(B.DISPLAY, 170)
    ft = B.font(B.BODY_SEMI, 54)
    tag = "Fame ke peeche ki story. Receipts ke saath."

    def frame(i):
        t = i / fps
        img = base.copy()
        d = ImageDraw.Draw(img)
        # red slash sweeps across
        k = ease(t / 0.6)
        d.polygon([(-400 + k * 2800, 0), (-160 + k * 2800, 0), (-560 + k * 2800, H), (-800 + k * 2800, H)], fill=B.RED)
        # mark drops in with scale
        sc = 0.6 + 0.4 * ease((t - 0.3) / 0.5)
        if t > 0.3:
            m = mark.resize((int(300 * sc), int(300 * sc)))
            img.paste(m, ((W - m.width) // 2, 170 + (300 - m.height) // 2), m)
        # wordmark letters reveal
        text = "SCENE KA SACH"
        n = int(len(text) * ease((t - 0.8) / 0.9))
        shown = text[:n]
        if shown:
            full_w = d.textlength(text, font=f)
            x = (W - full_w) / 2
            split = "SCENE KA "
            a = shown[:len(split)]
            B.shadow_text(img, (x, 520), a, f, fill=B.WHITE)
            if len(shown) > len(split):
                B.shadow_text(img, (x + d.textlength(split, font=f), 520), shown[len(split):], f, fill=B.RED)
        if t > 1.9:
            a = ease((t - 1.9) / 0.6)
            col = tuple(int(B.CHARCOAL[j] + (B.GOLD[j] - B.CHARCOAL[j]) * a) for j in range(3))
            d.text(((W - d.textlength(tag, font=ft)) / 2, 750), tag, font=ft, fill=col)
        if t > dur - 0.4:  # fade to black
            img = Image.blend(img, Image.new("RGB", (W, H), B.BLACK), ease((t - (dur - 0.4)) / 0.4))
        return img

    out = OUT / "intro.mp4"
    hit, riser = audio_lib.sfx("hit"), audio_lib.sfx("riser")
    _ff_frames((frame(i) for i in range(int(dur * fps))), out, fps,
               ["-i", str(riser), "-i", str(hit), "-filter_complex",
                "[1:a]volume=0.6[r];[2:a]adelay=700|700[h];[r][h]amix=inputs=2:normalize=0,apad[a]", "-map", "0:v", "-map", "[a]"], dur)
    return out


def outro(fps: int = 30, dur: float = 12.0) -> Path:
    """End-screen friendly: leaves two clean zones for YouTube end-screen elements (video + subscribe)."""
    W, H = 1920, 1080
    base = B.grain(B.gradient(W, H), seed=9)
    d = ImageDraw.Draw(base)
    f = B.font(B.DISPLAY, 96)
    ft = B.font(B.BODY_SEMI, 44)
    # placeholder frames (subtle) where end-screen elements will be placed in YouTube Studio
    d.rectangle([180, 380, 180 + 880, 380 + 495], outline=B.CHARCOAL_2, width=6)
    d.ellipse([1300, 430, 1700, 830], outline=B.CHARCOAL_2, width=6)
    mark = B.logo_mark(120)

    def frame(i):
        t = i / fps
        img = base.copy()
        dd = ImageDraw.Draw(img)
        a = ease(t / 0.6)
        y = int(120 - 40 * (1 - a))
        B.shadow_text(img, (180, y), "AGLA SCENE DEKHO", f, fill=B.WHITE)
        dd.text((182, y + 120), "Sources aur references description mein.", font=ft, fill=B.GOLD)
        img.paste(mark, (W - 300, 120), mark)
        dd.rectangle([0, H - 14, int(W * min(1, t / dur)), H], fill=B.RED)
        return img

    out = OUT / "outro.mp4"
    bed = audio_lib.bed("uplifting")
    _ff_frames((frame(i) for i in range(int(dur * fps))), out, fps,
               ["-i", str(bed), "-filter_complex", f"[1:a]atrim=0:{dur},afade=t=out:st={dur - 2}:d=2,volume=-6dB[a]",
                "-map", "0:v", "-map", "[a]"], dur)
    return out


def build_all() -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    logo().save(OUT / "logo.png")
    logo(1024).save(OUT / "logo_1024.png")
    profile().save(OUT / "profile_800.png")
    banner().save(OUT / "banner_2560x1440.png")
    B.logo_mark(150).save(OUT / "watermark_150.png")  # YouTube branding watermark
    intro()
    outro()
    meta = {"intro": 4.0, "outro": 12.0}
    (OUT / "bookends.json").write_text(json.dumps(meta))
    return {"files": sorted(p.name for p in OUT.iterdir()), **meta}


if __name__ == "__main__":
    print(build_all())
