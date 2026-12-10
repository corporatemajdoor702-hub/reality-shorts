"""YouTube Analytics sync + weekly report + self-improvement signals.

API notes (honest limits):
 - Impressions/CTR are requested via videoThumbnailImpressions / videoThumbnailImpressionsClickRate.
   If your channel/API version does not return them, they are recorded as NULL (check Studio).
 - 'Returning viewers' is not exposed by the Analytics API; it is reported as unavailable.
"""
from __future__ import annotations
import json
from datetime import date, timedelta
from pathlib import Path
from core.config import data
from core.log import get
from database import db

log = get("analytics")
def insights_path():
    return data("analytics") / "insights.json"


def _svc():
    from publishing.youtube import service
    return service("youtubeAnalytics", "v2")


def sync(days: int = 28) -> int:
    yta = _svc()
    end = date.today()
    start = end - timedelta(days=days)
    n = 0
    for v in db.q("SELECT youtube_id FROM videos WHERE youtube_id IS NOT NULL"):
        base = dict(ids="channel==MINE", startDate=start.isoformat(), endDate=end.isoformat(), dimensions="day",
                    filters=f"video=={v['youtube_id']}")
        r = yta.reports().query(metrics="views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,"
                                        "subscribersGained,subscribersLost", **base).execute()
        imp = {}
        try:
            r2 = yta.reports().query(metrics="videoThumbnailImpressions,videoThumbnailImpressionsClickRate", **base).execute()
            imp = {row[0]: row[1:] for row in r2.get("rows", [])}
        except Exception as e:
            log.info("impressions/CTR not available via API: %s", str(e)[:120])
        for row in r.get("rows", []):
            day, views, mins, avd, avp, sg, sl = row
            i = imp.get(day, [None, None])
            db.ex("INSERT OR REPLACE INTO analytics(youtube_id,day,views,impressions,ctr,avg_view_duration,avg_view_pct,"
                  "watch_minutes,subs_gained,subs_lost) VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (v["youtube_id"], day, views, i[0], i[1], avd, avp, mins, sg, sl))
            n += 1
    return n


def retention(youtube_id: str) -> list[tuple[float, float]]:
    yta = _svc()
    r = yta.reports().query(ids="channel==MINE", startDate="2020-01-01", endDate=date.today().isoformat(),
                            metrics="audienceWatchRatio", dimensions="elapsedVideoTimeRatio",
                            filters=f"video=={youtube_id}").execute()
    return [(row[0], row[1]) for row in r.get("rows", [])]


def traffic_sources(days: int = 28) -> list[dict]:
    yta = _svc()
    end = date.today()
    r = yta.reports().query(ids="channel==MINE", startDate=(end - timedelta(days=days)).isoformat(),
                            endDate=end.isoformat(), metrics="views", dimensions="insightTrafficSourceType",
                            sort="-views").execute()
    return [{"source": a, "views": b} for a, b in r.get("rows", [])]


def drop_off(curve: list[tuple[float, float]], duration: float) -> dict:
    """Hook retention at ~30s and the steepest drop afterwards."""
    if not curve:
        return {}
    at30 = min(curve, key=lambda p: abs(p[0] * duration - 30))[1]
    worst, worst_at = 0.0, None
    for (x0, y0), (x1, y1) in zip(curve, curve[1:]):
        if x0 * duration < 30:
            continue
        if y0 - y1 > worst:
            worst, worst_at = y0 - y1, x1 * duration
    return {"retention_30s": round(at30, 3), "steepest_drop_at_s": round(worst_at or 0, 1), "drop": round(worst, 3)}


def summary() -> list[dict]:
    return db.q("""SELECT v.id, v.kind, v.youtube_id, t.title, t.category, v.duration_s, v.thumbnail_path,
                          SUM(a.views) views, SUM(a.watch_minutes) watch_minutes, AVG(a.avg_view_pct) avg_pct,
                          AVG(a.ctr) ctr, SUM(a.impressions) impressions, SUM(a.subs_gained)-SUM(a.subs_lost) net_subs
                   FROM videos v JOIN topics t ON t.id=v.topic_id LEFT JOIN analytics a ON a.youtube_id=v.youtube_id
                   WHERE v.youtube_id IS NOT NULL GROUP BY v.id ORDER BY views DESC""")


def learn(rows: list[dict]) -> dict:
    """Category multipliers fed back into topic scoring (bounded 0.8-1.25 so one hit can't dominate)."""
    cats: dict[str, list[float]] = {}
    for r in rows:
        if r["views"]:
            cats.setdefault(r["category"] or "other", []).append((r["views"] or 0) * (r["avg_pct"] or 30) / 100)
    if not cats:
        return {}
    overall = sum(sum(v) for v in cats.values()) / sum(len(v) for v in cats.values())
    mult = {c: round(max(0.8, min(1.25, (sum(v) / len(v)) / overall if overall else 1)), 3) for c, v in cats.items() if len(v) >= 2}
    ins = {"category_multiplier": mult, "updated": date.today().isoformat()}
    insights_path().write_text(json.dumps(ins, indent=1))
    return ins


def weekly_report() -> Path:
    rows = summary()
    L = [f"# SCENE KA SACH — weekly report ({date.today().isoformat()})", ""]
    if not rows:
        L.append("No published videos with analytics yet.")
    else:
        tv = sum(r["views"] or 0 for r in rows)
        L += [f"- Total views (28d window): **{tv:,}**", f"- Videos tracked: {len(rows)}", "",
              "| Video | Kind | Category | Views | Avg % viewed | CTR | Net subs |", "|---|---|---|---|---|---|---|"]
        for r in rows[:20]:
            ctr = f"{r['ctr']:.1f}%" if r["ctr"] is not None else "n/a"
            L.append(f"| [{r['title'][:50]}](https://youtu.be/{r['youtube_id']}) | {r['kind']} | {r['category']} | "
                     f"{r['views'] or 0:,} | {r['avg_pct'] or 0:.0f}% | {ctr} | {r['net_subs'] or 0} |")
        L += ["", "## Hooks & drop-off (long videos)"]
        for r in [x for x in rows if x["kind"] == "long"][:5]:
            try:
                d = drop_off(retention(r["youtube_id"]), r["duration_s"] or 600)
                flag = " ⚠️ weak hook" if d.get("retention_30s", 1) < 0.6 else ""
                L.append(f"- {r['title'][:60]}: 30s retention {d.get('retention_30s')}, steepest drop at {d.get('steepest_drop_at_s')}s{flag}")
            except Exception as e:
                L.append(f"- {r['title'][:60]}: retention unavailable ({str(e)[:80]})")
        with_ctr = [r for r in rows if r["ctr"] is not None]
        if with_ctr:
            avg = sum(r["ctr"] for r in with_ctr) / len(with_ctr)
            weak = [r for r in with_ctr if r["ctr"] < avg * 0.7]
            L += ["", "## Thumbnails", f"- Channel avg CTR: {avg:.1f}%"] + [f"- Weak: {r['title'][:60]} ({r['ctr']:.1f}%)" for r in weak]
        try:
            L += ["", "## Traffic sources"] + [f"- {t['source']}: {t['views']:,}" for t in traffic_sources()]
        except Exception as e:
            L += ["", f"Traffic sources unavailable: {str(e)[:100]}"]
        L += ["", "Returning viewers: not available via API — check YouTube Studio > Audience."]
        ins = learn(rows)
        L += ["", "## What the system will do next", f"- Category weighting: {ins.get('category_multiplier') or 'need ≥2 videos per category'}"]
    from core import budget
    b = budget.report()
    L += ["", "## Spend", f"- Metered this month: ₹{b['metered_inr']} | Subscriptions: ₹{sum(b['subscriptions_inr'].values())} | Cap: ₹{b['cap_inr']}"]
    out = data("analytics/reports") / f"weekly_{date.today().isoformat()}.md"
    out.write_text("\n".join(L), encoding="utf-8")
    return out


def public_stats() -> list[dict]:
    """Views/likes/comments of every uploaded video from the public Data API (YOUTUBE_API_KEY, 1 unit per 50 videos).
    Works without the Analytics scope; also stored in the analytics table under today's date."""
    from core.config import env
    from core.http import request
    key = env("YOUTUBE_API_KEY")
    vids = db.q("SELECT v.id, v.kind, v.youtube_id, v.publish_at, t.title, t.subject FROM videos v "
                "JOIN topics t ON t.id=v.topic_id WHERE v.youtube_id IS NOT NULL ORDER BY v.id")
    if not key or not vids:
        return []
    out = []
    for i in range(0, len(vids), 50):
        chunk = vids[i:i + 50]
        r = request("GET", "https://www.googleapis.com/youtube/v3/videos", retries=1, params={
            "part": "statistics,status,contentDetails", "id": ",".join(v["youtube_id"] for v in chunk), "key": key})
        if not r.ok:
            log.warning("public stats: HTTP %s %s", r.status_code, r.text[:200])
            continue
        got = {it["id"]: it for it in r.json().get("items", [])}
        for v in chunk:
            it = got.get(v["youtube_id"])
            st = (it or {}).get("statistics", {})
            row = {"video": v["id"], "kind": v["kind"], "youtube_id": v["youtube_id"], "publish_at": v["publish_at"],
                   "title": v["title"], "subject": v["subject"],
                   "visible": bool(it),   # private / scheduled videos are not returned to an API key
                   "views": int(st.get("viewCount", 0) or 0), "likes": int(st.get("likeCount", 0) or 0),
                   "comments": int(st.get("commentCount", 0) or 0),
                   "duration": (it or {}).get("contentDetails", {}).get("duration")}
            out.append(row)
            if it:
                db.ex("INSERT OR REPLACE INTO analytics(youtube_id,day,views) VALUES(?,date('now'),?)",
                      (v["youtube_id"], row["views"]))
    return out
