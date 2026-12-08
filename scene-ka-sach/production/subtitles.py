"""ASS subtitles with word-by-word highlight (karaoke) — brand colours, Hinglish-friendly font."""
from __future__ import annotations
from pathlib import Path

GOLD, WHITE, RED, CHAR = "&H004BA8D6", "&H00EAF1F4", "&H003928D6", "&H00231915"


def _ts(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def chunks(words: list[tuple[str, float, float]], max_chars: int, max_words: int) -> list[list[tuple[str, float, float]]]:
    out, cur = [], []
    for w in words:
        text = " ".join(x[0] for x in cur + [w])
        if cur and (len(text) > max_chars or len(cur) >= max_words):
            out.append(cur)
            cur = []
        cur.append(w)
        if w[0][-1:] in ".?!," and len(cur) >= 2:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def headline_events(heads: list[tuple[float, float, str]], w: int, h: int, short: bool) -> list[str]:
    """Animated on-screen headlines: a red tag that slides in, wipes open left-to-right (Shorts: pops with a small
    overshoot), holds, and fades out. heads: [(start, end, text), ...]"""
    out = []
    size = 60 if short else 54
    for s0, e0, text in heads:
        text = " ".join(str(text).replace("{", "(").replace("}", ")").split())[:48].upper()
        if not text or e0 - s0 < 0.8:
            continue
        tw = int(len(text) * size * 0.62) + 80          # generous width estimate for the wipe
        if short:
            x, y = w // 2, int(h * 0.84)
            anim = (f"\\an5\\pos({x},{y})\\fad(120,220)\\fscx60\\fscy60"
                    f"\\t(0,140,\\fscx108\\fscy108)\\t(140,240,\\fscx100\\fscy100)")
        else:
            x, y = 90, int(h * 0.075)
            x1, x2 = x - 30, x + tw
            anim = (f"\\an7\\move({x - 70},{y},{x},{y},0,320)\\fad(160,260)"
                    f"\\clip({x1},0,{x1 + 1},{h})\\t(0,380,\\clip({x1},0,{x2},{h}))")
        out.append(f"Dialogue: 1,{_ts(s0)},{_ts(e0)},Head,,0,0,0,,{{{anim}}}{text}")
    return out


def build(scene_words: list[tuple[float, list]], w: int, h: int, kind: str, out: Path,
          heads: list[tuple[float, float, str]] | None = None) -> Path:
    """scene_words: [(scene_start_seconds, [(word,start,end), ...]), ...]; heads: animated headlines"""
    short = kind == "short"
    size = 92 if short else 64
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,Hind,{size},{GOLD},{WHITE},{CHAR},&H80000000,-1,0,0,0,100,100,0,0,1,{6 if short else 3.2},{2 if short else 1.2},{5 if short else 2},80,80,{0 if short else 64},1
Style: Head,Hind,{60 if short else 54},{WHITE},{WHITE},{RED},{RED},-1,0,0,0,100,100,1,0,3,{14 if short else 11},0,7,40,40,40,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    flat = []
    for start, words in scene_words:
        for c in chunks(words, 18 if short else 44, 4 if short else 9):
            flat.append([(t, start + s, start + e) for t, s, e in c])
    for i, c in enumerate(flat):
        s0 = c[0][1]
        e0 = c[-1][2] + 0.25
        if i + 1 < len(flat):
            e0 = min(max(e0, c[-1][2]), flat[i + 1][0][1] - 0.01)
        parts, prev = [], s0
        for t, s, e in c:
            k = max(1, int(round((e - prev) * 100)))
            word = t.upper() if short else t
            parts.append(f"{{\\k{k}}}{word.replace('{', '(').replace('}', ')')}")
            prev = e
        pre = (f"{{\\an5\\pos({w // 2},{int(h * 0.66)})\\fscx70\\fscy70"
               f"\\t(0,90,\\fscx110\\fscy110)\\t(90,170,\\fscx100\\fscy100)}}") if short else ""
        lines.append(f"Dialogue: 0,{_ts(s0)},{_ts(e0)},Main,,0,0,0,,{pre}{' '.join(parts)}")
    lines += headline_events(heads or [], w, h, short)
    out.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    return out


def to_srt(scene_words: list[tuple[float, list]], out: Path, offset: float = 0.0) -> Path:
    """Plain SRT for uploading as YouTube captions (accessibility + SEO)."""
    flat = []
    for start, words in scene_words:
        for c in chunks(words, 42, 10):
            flat.append((start + c[0][1] + offset, start + c[-1][2] + offset, " ".join(x[0] for x in c)))

    def f(t):
        h, r = divmod(t, 3600)
        m, s = divmod(r, 60)
        return f"{int(h):02d}:{int(m):02d}:{int(s):02d},{int((s % 1) * 1000):03d}"
    out.write_text("\n".join(f"{i + 1}\n{f(a)} --> {f(b)}\n{t}\n" for i, (a, b, t) in enumerate(flat)), encoding="utf-8")
    return out
