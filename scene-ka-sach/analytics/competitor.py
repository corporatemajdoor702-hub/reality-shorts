"""Public-metadata analysis of a reference channel (titles, durations, cadence, views). No content is downloaded.
Usage:  python -m analytics.competitor @handle"""
from __future__ import annotations
import re
import statistics
import sys
from collections import Counter
from datetime import datetime
from core.config import data, env
from core.http import request

API = "https://www.googleapis.com/youtube/v3/"


def _get(path, **params):
    params["key"] = env("YOUTUBE_API_KEY")
    if not params["key"]:
        raise SystemExit("YOUTUBE_API_KEY missing")
    r = request("GET", API + path, params=params)
    r.raise_for_status()
    return r.json()


def iso_dur(s: str) -> int:
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    h, mi, se = (int(x or 0) for x in m.groups()) if m else (0, 0, 0)
    return h * 3600 + mi * 60 + se


def analyse(handle: str, n: int = 100) -> str:
    ch = _get("channels", part="snippet,statistics,contentDetails", forHandle=handle.lstrip("@"))
    if not ch.get("items"):
        raise SystemExit(f"channel {handle} not found")
    c = ch["items"][0]
    uploads = c["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, page = [], None
    while len(ids) < n:
        pl = _get("playlistItems", part="contentDetails", playlistId=uploads, maxResults=50, pageToken=page or "")
        ids += [i["contentDetails"]["videoId"] for i in pl["items"]]
        page = pl.get("nextPageToken")
        if not page:
            break
    vids = []
    for i in range(0, len(ids[:n]), 50):
        vids += _get("videos", part="snippet,contentDetails,statistics", id=",".join(ids[i:i + 50]))["items"]
    rows = [{"title": v["snippet"]["title"], "date": v["snippet"]["publishedAt"][:10], "dur": iso_dur(v["contentDetails"]["duration"]),
             "views": int(v["statistics"].get("viewCount", 0)), "tags": v["snippet"].get("tags", [])} for v in vids]
    shorts = [r for r in rows if r["dur"] <= 180]
    longs = [r for r in rows if r["dur"] > 180]
    dates = sorted(datetime.fromisoformat(r["date"]) for r in rows)
    weeks = max(1, (dates[-1] - dates[0]).days / 7) if dates else 1
    words = Counter(w.lower() for r in rows for w in re.findall(r"[A-Za-zऀ-ॿ]{3,}", r["title"]))
    L = [f"# Reference channel analysis — {c['snippet']['title']} ({handle})", "",
         f"- Subscribers: {c['statistics'].get('subscriberCount', 'hidden')} · Total views: {c['statistics'].get('viewCount')} · Videos: {c['statistics'].get('videoCount')}",
         f"- Sample: last {len(rows)} uploads ({dates[0].date() if dates else ''} → {dates[-1].date() if dates else ''})",
         f"- Cadence: {len(rows) / weeks:.1f} uploads/week · Shorts share: {len(shorts) / max(1, len(rows)):.0%}",
         f"- Long-form median duration: {statistics.median([r['dur'] for r in longs]) / 60:.1f} min" if longs else "- No long-form in sample",
         f"- Median views: long {statistics.median([r['views'] for r in longs]) if longs else 0:,.0f} · shorts {statistics.median([r['views'] for r in shorts]) if shorts else 0:,.0f}",
         "", "## Most frequent title words", ", ".join(f"{w} ({k})" for w, k in words.most_common(30)),
         "", "## Top 15 videos by views", "| Date | Title | Dur | Views |", "|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: -r["views"])[:15]:
        L.append(f"| {r['date']} | {r['title'][:80]} | {r['dur'] // 60}:{r['dur'] % 60:02d} | {r['views']:,} |")
    L += ["", "_Public metadata only. Use for market understanding; never copy titles, scripts, thumbnails or branding._"]
    out = data("analytics/reports") / f"reference_{handle.lstrip('@')}.md"
    out.write_text("\n".join(L), encoding="utf-8")
    return str(out)


if __name__ == "__main__":
    print(analyse(sys.argv[1] if len(sys.argv) > 1 else "@thekabhikabhiaditi"))
