"""What's trending on social media, and the person's own words as primary sources.

Trend signals (free):
  * YouTube India trending chart: Entertainment, People & Blogs, Comedy (YOUTUBE_API_KEY, 1 quota unit each)
  * Google Trends India daily searches RSS (with the news items Google attaches to each trend)
Evidence:
  * a YouTube video's own captions/transcript + description, fetched with yt-dlp (uses YT_COOKIES if set).
    A video on the subject's OWN channel is a primary source for what that person said or did on camera
    ("X ne apne vlog mein kaha ..."); fact-check gives it trust 'official'. Quotes are still verified
    verbatim against the transcript, and claims about OTHER people stay allegations that must be attributed.
"""
from __future__ import annotations
import html
import json
import re
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from core.config import env
from core.http import request
from core.log import get
from database import db

log = get("social")
OWN: set[str] = set()          # video URLs confirmed to be on the subject's own channel, or official show uploads
BROADCASTERS = re.compile(r"^(colors ?tv|colors|jiohotstar|jiohotstar reality|jiocinema|sony ?tv|sony ?sab|sony ?liv|"
                          r"mtv ?india|starplus|star ?plus|zee ?tv|zee5|amazon ?mx ?player|netflix india|prime video india|"
                          r"shark ?tank ?india)$", re.I)
YT_CATEGORIES = ("24", "22", "23")


def _watch(vid: str) -> str:
    return f"https://www.youtube.com/watch?v={vid}"


def yt_trending(per_category: int = 15) -> list[dict]:
    key = env("YOUTUBE_API_KEY")
    if not key or env("SSK_OFFLINE") == "1":
        return []
    out = []
    for cat in YT_CATEGORIES:
        try:
            r = request("GET", "https://www.googleapis.com/youtube/v3/videos", retries=1, params={
                "part": "snippet,statistics", "chart": "mostPopular", "regionCode": "IN", "videoCategoryId": cat,
                "maxResults": per_category, "key": key})
            db.ex("INSERT INTO quota(day,api,units) VALUES(date('now'),'youtube_data',1) "
                  "ON CONFLICT(day,api) DO UPDATE SET units=units+1")
            if not r.ok:
                log.warning("youtube trending %s: HTTP %s", cat, r.status_code)
                continue
            for i in r.json().get("items", []):
                sn = i["snippet"]
                views = int(i.get("statistics", {}).get("viewCount", 0) or 0)
                out.append({"title": f"[YouTube trending, {views:,} views] {sn['title']}", "url": _watch(i["id"]),
                            "publisher": f"YouTube: {sn.get('channelTitle', '')}", "date": sn.get("publishedAt", "")[:10],
                            "channel": sn.get("channelTitle", "")})
        except Exception as e:  # noqa: BLE001
            log.warning("youtube trending unavailable: %s", e)
    return out


def google_trends() -> list[dict]:
    if env("SSK_OFFLINE") == "1":
        return []
    try:
        r = request("GET", "https://trends.google.com/trending/rss?geo=IN", retries=1, timeout=30)
        if not r.ok:
            log.warning("google trends: HTTP %s", r.status_code)
            return []
        root = ET.fromstring(r.content)
    except Exception as e:  # noqa: BLE001
        log.warning("google trends unavailable: %s", e)
        return []
    ns = {"ht": "https://trends.google.com/trending/rss"}
    out = []
    for it in root.iter("item"):
        term = html.unescape(it.findtext("title") or "").strip()
        traffic = it.findtext("ht:approx_traffic", default="", namespaces=ns)
        for n in it.findall("ht:news_item", ns)[:2]:
            url = (n.findtext("ht:news_item_url", default="", namespaces=ns) or "").strip()
            title = html.unescape(n.findtext("ht:news_item_title", default="", namespaces=ns) or "").strip()
            if url and title:
                out.append({"title": f"[Google Trends: '{term}' {traffic} searches] {title}", "url": url,
                            "publisher": n.findtext("ht:news_item_source", default="", namespaces=ns) or "",
                            "date": (it.findtext("pubDate") or "")[:16]})
    return out


def trending() -> list[dict]:
    return yt_trending() + google_trends()


def _json3_text(p: Path) -> str:
    try:
        ev = json.loads(p.read_text(encoding="utf-8")).get("events", [])
    except Exception:  # noqa: BLE001
        return ""
    words = ["".join(s.get("utf8", "") for s in e.get("segs", []) or []) for e in ev]
    return re.sub(r"\s+", " ", " ".join(w for w in words if w.strip())).strip()


def yt_source(url: str, captions: bool = True) -> dict | None:
    """{title, channel, date, text} of a video (YouTube, or an Instagram/Facebook Reel if yt-dlp can read it):
    description + captions. Caption languages are tried one at a time (hi first): YouTube answers 429 when many
    caption tracks are requested at once from a cloud IP."""
    from production.excerpts import _ytdlp
    if env("SSK_OFFLINE") == "1":
        return None
    with tempfile.TemporaryDirectory() as td:
        r = _ytdlp(["--skip-download", "--write-info-json", "-o", str(Path(td) / "v.%(ext)s"), url], timeout=120)
        info_p = Path(td) / "v.info.json"
        if not info_p.exists():
            log.warning("video info unavailable for %s: %s", url, r.stderr.strip()[-200:])
            return None
        info = json.loads(info_p.read_text(encoding="utf-8"))
        caption = ""
        if captions and "youtube" in (info.get("extractor") or "").lower():
            have = set(info.get("subtitles") or {}) | set(info.get("automatic_captions") or {})
            for lang in [x for x in ("hi", "hi-orig", "en", "en-orig", "en-IN") if x in have][:3]:
                _ytdlp(["--skip-download", "--write-subs", "--write-auto-subs", "--sub-langs", lang,
                        "--sub-format", "json3", "-o", str(Path(td) / "c.%(ext)s"), url], timeout=90)
                got = sorted(Path(td).glob("c.*.json3"))
                caption = _json3_text(got[0]) if got else ""
                if caption:
                    break
    d = info.get("upload_date") or ""
    who = info.get("channel") or info.get("uploader") or ""
    text = (f"VIDEO TITLE: {info.get('title', '')}\nCHANNEL: {who}\n"
            f"DESCRIPTION: {(info.get('description') or '')[:2500]}\nTRANSCRIPT: {caption}")
    page = info.get("webpage_url") or url
    if "youtube" in (info.get("extractor") or "").lower() and info.get("id"):
        page = _watch(info["id"])
    return {"url": page, "title": info.get("title", ""), "channel": who,
            "date": f"{d[:4]}-{d[4:6]}-{d[6:]}" if len(d) == 8 else "", "text": text, "has_transcript": bool(caption),
            "description": info.get("description") or "", "platform": info.get("extractor_key") or ""}


def own_videos(subject: str, title: str = "", limit: int = 2) -> list[dict]:
    """Recent videos on the subject's own channel, as readable sources (transcripts)."""
    from production import excerpts
    out = []
    try:
        for c in excerpts.find_sources(subject, title, limit=limit):
            s = yt_source(c["url"])
            if s and s["has_transcript"]:
                OWN.add(s["url"])
                out.append({"url": s["url"], "title": s["title"], "publisher": f"YouTube: {s['channel']}",
                            "date": s["date"], "text": s["text"]})
    except Exception as e:  # noqa: BLE001
        log.warning("own-channel sources unavailable for %r: %s", subject, e)
    return out


def show_videos(subject: str, title: str = "", limit: int = 2) -> list[dict]:
    """Official broadcaster uploads (episodes, Weekend Ka Vaar clips, promos) about the subject: what actually AIRED.
    Read as sources only (transcript + description), never used as clips."""
    from production.excerpts import _norm, _ytdlp
    if not subject or env("SSK_OFFLINE") == "1":
        return []
    person = re.split(r"[(/,]", subject)[0].strip()
    toks = [t for t in _norm(person).split() if len(t) >= 3]
    out, seen = [], set()
    for q in (f"{person} {title}"[:120], f"{person} colors jiohotstar sony official", f"{person} official promo episode"):
        r = _ytdlp(["--flat-playlist", "--dump-json", f"ytsearch12:{q}"], timeout=90)
        for line in r.stdout.splitlines() if r.returncode == 0 else []:
            try:
                j = json.loads(line)
            except json.JSONDecodeError:
                continue
            ch = (j.get("channel") or j.get("uploader") or "").strip()
            if j.get("id") in seen or not BROADCASTERS.match(ch):
                continue
            if not any(t in _norm(j.get("title", "")).split() for t in toks if len(t) >= 4):
                continue                                    # must name this person (first or last name)
            seen.add(j["id"])
            v = yt_source(_watch(j["id"]))
            if v and (v["has_transcript"] or len(v["description"]) > 200):
                OWN.add(v["url"])
                out.append({"url": v["url"], "title": v["title"], "publisher": f"YouTube: {ch} (official upload)",
                            "date": v["date"], "text": v["text"]})
            if len(out) >= limit:
                return out
    return out
