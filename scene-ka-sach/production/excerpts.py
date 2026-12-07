"""Short credited excerpts from a person's OWN public YouTube uploads (commentary / fair dealing).

The owner turned this on 2026-12-06 and accepted the copyright risk (Content ID claims, possible strikes).
Limits, enforced here:
  * source = a video on the channel of the person the story is about (channel name matches the subject); if none,
    and excerpts.show_clips is on (owner choice 2026-12-07), an official broadcaster upload about them
    (Colors, JioHotstar, Sony, MTV...). Never films, news or fan/gossip channels.
  * each cut 3-6 s, all cuts <= excerpts.max_share of the video, narration always over it
    (clip's own sound kept quietly underneath at excerpts.audio_db, so the moment feels real)
  * shown inside a frame with a visible "Clip: <channel> / YouTube" credit; the source URL goes in the description
  * auto-pause: control flag excerpts_paused (set by check_strikes() or by hand: cli.py control ...)
Downloads use yt-dlp. YouTube sometimes blocks cloud IPs; then this returns nothing and the scene keeps its
normal visual. Optional secret YT_COOKIES (Netscape cookie file text) helps with that.
"""
from __future__ import annotations
import json
import os
import re
import subprocess
import tempfile
import unicodedata
from pathlib import Path
from core import control
from core.config import env, settings
from core.log import get
from database import db

log = get("excerpts")
BLOCK = re.compile(r"(t-series|zee|sony|colors|star ?plus|jio|hotstar|netflix|prime ?video|yash ?raj|dharma|"
                   r"eros|tips|saregama|aaj ?tak|ndtv|abp|india ?today|news|times ?now|republic|bollywood ?bubble|"
                   r"filmygyan|pinkvilla|instant ?bollywood|viral ?bhayani|voompla|"
                   # TV / reality shows: their channels belong to the broadcaster, never the person
                   r"shark ?tank|bigg ?boss|roadies|splitsvilla|khatron|kbc|kaun ?banega|indian ?idol|dance ?deewane|"
                   r"jhalak|laughter ?chefs|kapil ?sharma|mtv|star ?bharat|sab ?tv|&tv|tv ?show|"
                   # film companies / music labels: films are never a clip source
                   r"films?\b|productions?|pictures|studios?|entertainment|music|records|movies)", re.I)


def cfg() -> dict:
    return settings().get("excerpts", {})


def enabled() -> bool:
    return bool(cfg().get("enabled")) and control.get("excerpts_paused") != "1" and env("SSK_OFFLINE") != "1"


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]+", " ", s)


def channel_matches(subject: str, channel: str) -> bool:
    """True if the channel is plausibly the subject's own: every name token of the subject (>= 3 letters)
    appears in the channel name, e.g. 'Sourav Joshi' -> 'Sourav Joshi Vlogs'. Blocked studio/OTT/news names never match."""
    allow = [_norm(a).strip() for a in cfg().get("allow_channels", [])]
    ch = _norm(channel)
    if ch.strip() in allow:
        return True
    if not subject or BLOCK.search(channel or ""):
        return False
    names = [n.strip() for n in re.split(r"[()/,]|\baka\b", subject) if n.strip()]  # "Aarti Gill (OZiva / Shark Tank)"
    return any(_name_match(n, ch) for n in names)


def _name_match(name: str, ch: str) -> bool:
    toks = [t for t in _norm(name).split() if len(t) >= 3]
    words = set(ch.split())
    squashed = ch.replace(" ", "")
    return bool(toks) and all(t in words or t in squashed for t in toks)


def _ytdlp(args: list[str], timeout: int = 180) -> subprocess.CompletedProcess:
    base = ["yt-dlp", "--no-warnings", "--no-playlist", "--socket-timeout", "20"]
    cookies = env("YT_COOKIES")
    if cookies:
        p = Path(tempfile.gettempdir()) / "ssk_yt_cookies.txt"
        if not p.exists():
            p.write_text(cookies if cookies.endswith("\n") else cookies + "\n", encoding="utf-8")
            os.chmod(p, 0o600)
        base += ["--cookies", str(p)]
    return subprocess.run(base + args, capture_output=True, text=True, timeout=timeout)


def find_source(subject: str, title: str = "") -> dict | None:
    """Most relevant public upload on the subject's own channel: {id, url, title, channel, duration}."""
    got = find_sources(subject, title, limit=1)
    return got[0] if got else None


def find_sources(subject: str, title: str = "", limit: int = 3) -> list[dict]:
    """Public uploads on the subject's own channel, most relevant first."""
    if not subject:
        return []
    person = re.split(r"[(/,]", subject)[0].strip() or subject
    seen, cands = set(), []
    for q in (f"{person} {title}"[:120], f"{person} vlog", f"{person} official", person):
        r = _ytdlp(["--flat-playlist", "--dump-json", f"ytsearch10:{q}"], timeout=90)
        if r.returncode != 0:
            log.warning("yt search failed (%s): %s", q, r.stderr.strip()[-300:])
            continue
        for line in r.stdout.splitlines():
            try:
                j = json.loads(line)
            except json.JSONDecodeError:
                continue
            ch = j.get("channel") or j.get("uploader") or ""
            dur = j.get("duration") or 0
            if j.get("id") in seen or not channel_matches(subject, ch) or not (30 <= dur <= 4 * 3600):
                continue
            if "/shorts/" in (j.get("url") or ""):
                continue
            seen.add(j["id"])
            cands.append({"id": j["id"], "url": f"https://www.youtube.com/watch?v={j['id']}", "title": j.get("title", ""),
                          "channel": ch, "duration": float(dur)})
        if len(cands) >= limit:
            break
    return cands[:limit]


def find_show_source(subject: str, title: str = "") -> dict | None:
    """An official broadcaster upload (episode clip / promo) about the subject. Owner turned this on 2026-12-07
    (excerpts.show_clips); higher Content ID risk than the person's own channel."""
    from agents.social import BROADCASTERS
    if not subject or not cfg().get("show_clips"):
        return None
    person = re.split(r"[(/,]", subject)[0].strip()
    toks = [t for t in _norm(person).split() if len(t) >= 3]
    for q in (f"{person} {title}"[:120], f"{person} colors jiohotstar sony official", f"{person} episode", person):
        r = _ytdlp(["--flat-playlist", "--dump-json", f"ytsearch12:{q}"], timeout=90)
        for line in r.stdout.splitlines() if r.returncode == 0 else []:
            try:
                j = json.loads(line)
            except json.JSONDecodeError:
                continue
            ch = (j.get("channel") or j.get("uploader") or "").strip()
            dur = j.get("duration") or 0
            named = any(t in _norm(j.get("title", "")).split() for t in toks if len(t) >= 4)
            if BROADCASTERS.match(ch) and named and 30 <= dur <= 4 * 3600:
                return {"id": j["id"], "url": f"https://www.youtube.com/watch?v={j['id']}", "title": j.get("title", ""),
                        "channel": ch, "duration": float(dur)}
    return None


def moments(duration: float, n: int, clip: float) -> list[float]:
    """n start times spread over the middle of the video (skip intros/outros, where sponsor reads usually are)."""
    lo, hi = duration * 0.15, max(duration * 0.85 - clip, duration * 0.15)
    if n <= 1:
        return [round((lo + hi) / 2, 1)]
    return [round(lo + (hi - lo) * i / (n - 1), 1) for i in range(n)]


def cut(src: dict, start: float, seconds: float, out: Path) -> Path | None:
    """Download only [start, start+seconds] of the video (with its audio), <= 1080p."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmpl = str(out.with_suffix("")) + ".%(ext)s"
    r = _ytdlp(["-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b",
                "--merge-output-format", "mp4",
                "--download-sections", f"*{start:.1f}-{start + seconds:.1f}", "--force-keyframes-at-cuts",
                "-o", tmpl, src["url"]], timeout=300)
    got = sorted(out.parent.glob(out.stem + ".*"))
    got = [g for g in got if g.suffix in (".mp4", ".webm", ".mkv")]
    if r.returncode != 0 or not got or got[0].stat().st_size < 20_000:
        log.warning("excerpt download failed %s @%.1f: %s", src["id"], start, r.stderr.strip()[-300:])
        return None
    return got[0]


def plan(scenes: list[dict], slots: list[float], subject: str, title: str, workdir: Path, video_id=None) -> dict[int, dict]:
    """Pick scenes for excerpts and fetch them. Returns {scene_index: visual dict for the renderer}."""
    if not enabled():
        return {}
    c = cfg()
    lo, hi = float(c.get("min_seconds", 3)), float(c.get("max_seconds", 6))
    budget = sum(slots) * float(c.get("max_share", 0.25))
    try:
        src = find_source(subject, title) or find_show_source(subject, title)
    except Exception as e:  # noqa: BLE001 - network/tool problems must never break a render
        log.warning("excerpt source search failed: %s", e)
        return {}
    if not src:
        log.info("no own-channel YouTube source for %r: no excerpts", subject)
        return {}
    # scenes the script marked "clip" first, then plain narration scenes; never the opening card or data cards
    order = {"clip": 0, "photo": 1, "stock": 1, "documentary_bg": 2, "text_reveal": 2, "": 2, None: 2}
    cand = [i for i, sc in enumerate(scenes) if i > 0 and (sc.get("visual") or {}).get("type") in order]
    marked = [i for i in cand if (scenes[i].get("visual") or {}).get("type") == "clip"]
    rest = [i for i in cand if i not in marked][::2]  # sparse: every 2nd unmarked scene
    chosen, used = [], 0.0
    for i in sorted(marked) + sorted(rest):
        d = min(slots[i], hi * 6, budget - used)  # cover the whole scene if the budget allows (<= 6 cuts)
        if d < lo or slots[i] - d > 4.0:         # never a freeze longer than 4 s at the end of a scene
            continue
        n = max(1, -(-d // hi))
        chosen.append((i, int(n), d))
        used += d
    if not chosen:
        return {}
    chosen.sort()
    starts = iter(moments(src["duration"], sum(n for _, n, _ in chosen), hi))
    out, credit, failed_first = {}, f"Clip: {src['channel']} / YouTube", False
    from production.visuals import record_asset
    for i, n, d in chosen:
        parts = []
        for k in range(n):
            seg = min(hi, d - k * hi)
            st = next(starts)
            if seg < 0.5:
                continue
            try:
                p = cut(src, st, seg + 0.3, workdir / "excerpts" / f"ex_{i:03d}_{k}_{src['id']}")
            except Exception as e:  # noqa: BLE001
                log.warning("excerpt cut failed: %s", e)
                p = None
            if not p:
                break
            parts.append((p, seg))
        if not parts:
            if not out:  # first scene failed (likely blocked): don't hammer YouTube for the rest
                failed_first = True
                break
            continue
        for p, _ in parts:
            record_asset(video_id, p, "video", "youtube_excerpt", "fair-dealing excerpt (commentary)", src["url"],
                         src["channel"], f"{credit} — {src['title'][:80]} {src['url']}")
        out[i] = {"path": str(parts[0][0]), "parts": [(str(p), sg) for p, sg in parts], "video": True, "excerpt": True,
                  "seconds": sum(sg for _, sg in parts), "credit": credit, "origin": "youtube_excerpt",
                  "license": "fair-dealing excerpt (commentary)", "attribution": credit, "source_url": src["url"]}
    if failed_first:
        log.warning("excerpt download blocked/failed: scenes keep their normal visuals")
    log.info("excerpts: %d scenes from %s (%s), %.1f s of %.1f s", len(out), src["channel"], src["id"],
             sum(v["seconds"] for v in out.values()), sum(slots))
    return out


def check_strikes() -> dict:
    """Pause excerpts if YouTube rejected/blocked any of our uploads for copyright.
    Needs a token with youtube.readonly; with the upload-only token this reports 'unknown'."""
    from publishing import youtube
    ids = [r["youtube_id"] for r in db.q("SELECT youtube_id FROM videos WHERE youtube_id IS NOT NULL "
                                          "ORDER BY id DESC LIMIT 50")]
    if not ids:
        return {"checked": 0}
    try:
        items = youtube.service().videos().list(part="status,contentDetails", id=",".join(ids)).execute().get("items", [])
    except Exception as e:  # noqa: BLE001
        return {"unknown": str(e)[:160]}
    bad = [i["id"] for i in items
           if i["status"].get("rejectionReason") in ("copyright", "claim")
           or i.get("contentDetails", {}).get("regionRestriction", {}).get("blocked")]
    if bad:
        control.set("excerpts_paused", "1")
        db.event("error", "excerpts", f"copyright problem on {bad}: excerpts PAUSED until the owner reviews "
                                      "(cli.py control resume-excerpts)")
    return {"checked": len(items), "copyright_problems": bad}
