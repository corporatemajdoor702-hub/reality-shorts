"""The channel's own animated host ("Sach Bhai"): an ORIGINAL cartoon character, not a likeness of any real person.

He sits in a round corner badge, lip-syncs to the narration (mouth shape from the voice loudness frame by frame),
blinks every few seconds and bobs gently. Built from 6 drawn PNG states and an ffmpeg concat list, so it costs
nothing and needs no GPU. The renderer overlays it with `-f concat -safe 0 -i <list>` (see renderer.render).
"""
from __future__ import annotations
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw
from production import brand as B

SKIN, SKIN_D = (196, 134, 92), (160, 102, 66)
HAIR = (24, 20, 22)


def draw(mouth: int, blink: bool, size: int) -> Image.Image:
    """mouth: 0 closed, 1 half open, 2 open. Drawn at 4x and downsampled for smooth edges."""
    s = size * 4
    u = s / 100
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    def E(x0, y0, x1, y1, **k):
        d.ellipse([x0 * u, y0 * u, x1 * u, y1 * u], **k)

    E(5, 5, 95, 95, fill=B.CHARCOAL + (255,))
    d.pieslice([12 * u, 66 * u, 88 * u, 130 * u], 180, 360, fill=B.WHITE + (255,))        # shirt
    d.polygon([(40 * u, 68 * u), (50 * u, 80 * u), (60 * u, 68 * u)], fill=SKIN_D + (255,))  # neck
    d.polygon([(47 * u, 78 * u), (53 * u, 78 * u), (55 * u, 95 * u), (45 * u, 95 * u)], fill=B.RED + (255,))  # tie
    E(27, 20, 73, 72, fill=SKIN + (255,))                      # head
    E(23, 40, 31, 54, fill=SKIN_D + (255,))                    # ears
    E(69, 40, 77, 54, fill=SKIN_D + (255,))
    d.chord([26 * u, 13 * u, 74 * u, 43 * u], 180, 360, fill=HAIR + (255,))   # hair + quiff
    E(42, 11, 62, 22, fill=HAIR + (255,))
    for cx in (40, 60):                                        # eyes
        if blink:
            d.line([(cx - 5) * u, 44 * u, (cx + 5) * u, 44 * u], fill=HAIR + (255,), width=int(2.2 * u))
        else:
            E(cx - 6, 37, cx + 6, 50, fill=(255, 255, 255, 255))
            E(cx - 3, 40, cx + 3, 48, fill=HAIR + (255,))
            E(cx - 1, 41, cx + 1, 43, fill=(255, 255, 255, 255))
        d.line([(cx - 7) * u, 33 * u, (cx + 6) * u, 31.5 * u], fill=HAIR + (255,), width=int(2.6 * u))  # brows
    d.ellipse([47.5 * u, 50 * u, 52.5 * u, 56 * u], fill=SKIN_D + (255,))  # nose
    if mouth == 0:
        d.arc([42 * u, 55 * u, 58 * u, 64 * u], 20, 160, fill=(90, 30, 30, 255), width=int(2.2 * u))
    else:
        h = 5 if mouth == 1 else 10
        E(43, 58, 57, 58 + h, fill=(90, 24, 30, 255))
        if mouth == 2:
            E(46, 63, 54, 68, fill=(220, 90, 100, 255))        # tongue
        d.rectangle([45 * u, 58 * u, 55 * u, 59.6 * u], fill=(255, 255, 255, 255))  # teeth
    d.line([22 * u, 84 * u, 28 * u, 99 * u], fill=(110, 70, 40, 255), width=int(4.5 * u))   # magnifying glass
    E(11, 63, 33, 85, fill=B.GOLD + (255,))
    E(14, 66, 30, 82, fill=(170, 215, 240, 255))
    E(17, 68, 22, 73, fill=(235, 248, 255, 255))
    mask = Image.new("L", (s, s), 0)                           # keep the character inside the badge
    ImageDraw.Draw(mask).ellipse([5 * u, 5 * u, 95 * u, 95 * u], fill=255)
    badge = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(badge).ellipse([1 * u, 1 * u, 99 * u, 99 * u], fill=B.RED + (255,))
    badge.paste(img, (0, 0), mask)
    return badge.resize((size, size), Image.LANCZOS)


def mouth_track(wav: Path, fps: int) -> list[int]:
    """Mouth state per video frame from the narration loudness."""
    import numpy as np   # lazy: a missing numpy only skips the host, never the whole render
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(wav), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    hop = 16000 // fps
    n = len(x) // hop
    if n == 0:
        return []
    rms = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(axis=1))
    ref = float(np.percentile(rms, 95)) or 1.0
    st = np.where(rms < 0.12 * ref, 0, np.where(rms < 0.45 * ref, 1, 2))
    out = [int(v) for v in st]
    for i in range(1, len(out) - 1):          # no single-frame flicker
        if out[i - 1] == out[i + 1] != out[i]:
            out[i] = out[i - 1]
    return out


def build(wav: Path, fps: int, size: int, workdir: Path) -> Path:
    """Draws the states and writes an ffmpeg concat list (run-length encoded frames). Returns the list path."""
    d = workdir / "mascot"
    d.mkdir(parents=True, exist_ok=True)
    for m in (0, 1, 2):
        for b in (0, 1):
            draw(m, bool(b), size).save(d / f"m{m}b{b}.png")
    track = mouth_track(wav, fps)
    blink_every, blink_len = int(fps * 3.7), max(2, fps // 10)
    states = [(m, 1 if (i % blink_every) < blink_len and i > fps else 0) for i, m in enumerate(track)]
    lines, i = ["ffconcat version 1.0"], 0
    while i < len(states):
        j = i
        while j < len(states) and states[j] == states[i]:
            j += 1
        f = d / f"m{states[i][0]}b{states[i][1]}.png"
        lines += [f"file '{f.as_posix()}'", f"duration {(j - i) / fps:.4f}"]
        i = j
    if states:
        lines.append(f"file '{(d / 'm0b0.png').as_posix()}'")   # concat demuxer needs a final entry
    out = d / "mascot.ffconcat"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def position(kind: str, W: int, H: int, size: int) -> tuple[int, int]:
    """Short: on the bottom-right corner of the clip window, like a reaction cam. Long: bottom-left."""
    if kind == "short":
        from production.visuals import excerpt_box
        x, y, bw, bh = excerpt_box(W, H)
        return x + bw - size + 20, y + bh - size - 10
    return 40, H - size - 50
