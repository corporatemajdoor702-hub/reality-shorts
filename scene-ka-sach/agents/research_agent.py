"""Topic discovery: gather signals -> ask grounded LLM for 20 ideas -> rescore -> dedupe -> select."""
from __future__ import annotations
from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.parse import quote_plus
from agents import llm, prompts
from agents.textutil import domain, normalize, similarity
from core import control
from core.config import env, settings
from core.http import request
from core.log import get
from database import db

log = get("research")

WEIGHTS = {"audience_interest": 0.22, "relevance": 0.12, "search_demand": 0.16, "originality": 0.12,
           "storytelling": 0.16, "source_availability": 0.14, "feasibility": 0.08}

SIGNAL_QUERIES = ["Bigg Boss", "Roadies", "Bollywood controversy", "Indian YouTuber", "Indian influencer",
                  "Shark Tank India", "reality show India", "creator economy India", "Bollywood box office"]


def gather_signals(limit: int = 60) -> list[str]:
    """Headlines from Google News RSS + India 'Entertainment' trending chart (if YouTube key set).
    Network failures are tolerated: the grounded LLM search still runs."""
    out: list[str] = []
    try:
        import feedparser
        for qy in SIGNAL_QUERIES:
            url = f"https://news.google.com/rss/search?q={quote_plus(qy)}+when:7d&hl=en-IN&gl=IN&ceid=IN:en"
            r = request("GET", url, retries=1, timeout=20)
            if r.ok:
                out += [f"[news] {e.title}" for e in feedparser.parse(r.content).entries[:6]]
    except Exception as e:
        log.warning("news signals unavailable: %s", e)
    key = env("YOUTUBE_API_KEY")
    if key:
        try:
            r = request("GET", "https://www.googleapis.com/youtube/v3/videos", retries=1, params={
                "part": "snippet", "chart": "mostPopular", "regionCode": "IN", "videoCategoryId": "24",
                "maxResults": 25, "key": key})
            if r.ok:
                out += [f"[yt-trending] {i['snippet']['title']}" for i in r.json().get("items", [])]
                db.ex("INSERT INTO quota(day,api,units) VALUES(date('now'),'youtube_data',1) "
                      "ON CONFLICT(day,api) DO UPDATE SET units=units+1")
        except Exception as e:
            log.warning("youtube trending unavailable: %s", e)
    return out[:limit]


def existing_titles() -> list[str]:
    return [r["title"] for r in db.q("SELECT title FROM topics WHERE status!='rejected' ORDER BY id DESC LIMIT 300")]


def is_duplicate(title: str, subject: str, pool: list[str], thr: float | None = None) -> bool:
    thr = thr or settings()["research"]["dedupe_similarity"]
    return any(similarity(title, t) >= thr for t in pool)


def category_multiplier(cat: str) -> float:
    import json
    from core.config import data
    p = data("analytics") / "insights.json"
    if p.exists():
        return float(json.loads(p.read_text()).get("category_multiplier", {}).get(cat, 1.0))
    return 1.0


def rescore(item: dict, pool: list[str], grounding: list[dict]) -> tuple[float, dict]:
    cfg = settings()["research"]
    s = {k: float(item.get("scores", {}).get(k, 5)) for k in WEIGHTS}
    # source availability: trust our own count of reputable URLs over the model's self-rating
    rep = set(cfg["reputable_domains"])
    urls = item.get("seed_sources", []) + [g["uri"] for g in grounding if item.get("subject", "").lower() in (g.get("title", "") + g["uri"]).lower()]
    n_rep = len({domain(u) for u in urls if any(domain(u).endswith(d) for d in rep)})
    s["source_availability"] = min(s["source_availability"], 3 + 2.5 * n_rep)
    # originality: penalize closeness to anything we've done
    closest = max([similarity(item["title"], t) for t in pool] or [0])
    s["originality"] = min(s["originality"], 10 * (1 - closest) + 1)
    score = sum(s[k] * w for k, w in WEIGHTS.items())
    score *= category_multiplier(item.get("category", ""))
    if item.get("sensitivity") == "high":
        score -= 0.75  # needs extra evidence and human review; deprioritise
    return round(score, 2), s


def research_mode() -> str:
    from datetime import date
    m = settings()["research"].get("mode", "auto")
    if m != "auto":
        return m
    from agents.llm import provider
    if provider() == "claude":
        return "rss"  # news-feed research + verbatim quote checks; Claude needs no search grounding
    until = control.get("grounding_unavailable_until")
    return "rss" if until and until >= date.today().isoformat() else "grounded"


def mark_grounding_unavailable(days: int = 7) -> None:
    from datetime import date, timedelta
    control.set("grounding_unavailable_until", (date.today() + timedelta(days=days)).isoformat())


def run_cycle(n: int | None = None) -> list[int]:
    control.check("research cycle")
    if research_mode() == "rss":
        return run_cycle_rss(n)
    try:
        return _run_cycle_grounded(n)
    except llm.LLMError as e:
        if "429" in str(e) and settings()["research"].get("mode", "auto") == "auto":
            log.warning("grounded search unavailable (%s) — switching to RSS research for 7 days", str(e)[:120])
            mark_grounding_unavailable()
            return run_cycle_rss(n)
        raise


def performance(limit: int = 8) -> str:
    """Our best and worst videos by views (latest public count, published > 1 day ago)."""
    rows = db.q("SELECT v.kind, t.title, t.subject, MAX(a.views) views FROM videos v JOIN topics t ON t.id=v.topic_id "
                "JOIN analytics a ON a.youtube_id=v.youtube_id WHERE v.publish_at <= strftime('%Y-%m-%dT%H:%M:%SZ','now','-1 day') "
                "GROUP BY v.id ORDER BY views DESC")
    if not rows:
        return "(no data yet)"
    def fmt(r):
        return f"- {r['views']:,} views ({r['kind']}): {r['title'][:90]} [{r['subject']}]"
    top, bottom = rows[:limit], [r for r in rows[-limit:] if r not in rows[:limit]]
    return "BEST:\n" + "\n".join(map(fmt, top)) + ("\nWORST:\n" + "\n".join(map(fmt, bottom)) if bottom else "")


def run_cycle_rss(n: int | None = None) -> list[int]:
    from agents import news
    cfg = settings()["research"]
    n = n or cfg["topics_per_cycle"]
    pool = existing_titles()
    from agents import social, tips
    issues = tips.open_tips()
    heads = tips.signals(issues) + social.trending()   # owner's tips first, then what India is watching/searching
    for qy in SIGNAL_QUERIES:
        heads += news.search(qy, days=7, limit=8)
    seen, uniq = set(), []
    for h in heads:
        k = h["title"].lower()[:70]
        if k not in seen:
            seen.add(k)
            uniq.append(h)
    if len(uniq) < 5:
        raise RuntimeError(f"only {len(uniq)} headlines found — news feeds unavailable")
    uniq = uniq[:70]
    today = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y-%m-%d")
    lines = "\n".join(f"{i + 1}. {h['title']} — {h['publisher']} ({h['date']})" for i, h in enumerate(uniq))
    res = llm.complete("research_topics_rss", prompts.RESEARCH_SYSTEM, prompts.RSS_RESEARCH_PROMPT.format(
        today=today, headlines=lines, existing="\n".join(pool[:120]) or "(none)", n=n, performance=performance()))
    items = res.data if isinstance(res.data, list) else res.data.get("topics", [])
    ids, used_tips = [], {}
    for it in items:
        if not it.get("title") or is_duplicate(it["title"], it.get("subject", ""), pool):
            continue
        hs = [uniq[i - 1] for i in it.get("headline_ids", []) if isinstance(i, int) and 0 < i <= len(uniq)]
        if not hs:
            continue  # not anchored on a real headline -> discard
        it["seed_sources"] = [h["url"] for h in hs]
        score, scores = rescore(it, pool, [])
        tip_ids = {h["tip_issue"] for h in hs if h.get("tip_issue")}
        if tip_ids:
            score += cfg.get("tip_bonus", 3)
            for n in tip_ids:
                used_tips.setdefault(n, []).append(it["title"])
        tid = db.ex("INSERT INTO topics(title,normalized,subject,category,angle,kind,scores_json,score,sensitivity,seed_sources_json,search_query) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (it["title"], normalize(it["title"]), it.get("subject"), it.get("category"), it.get("angle"),
                     "short" if it.get("format_fit") == "short" else "long", db.jdump(scores), score,
                     it.get("sensitivity", "low"), db.jdump(hs), it.get("search_query") or it.get("subject")))
        pool.append(it["title"])
        ids.append(tid)
    try:
        tips.report(issues, used_tips)
    except Exception as e:  # noqa: BLE001
        log.warning("could not update tip issues: %s", e)
    db.event("info", "research", f"RSS cycle added {len(ids)} candidates from {len(items)} ideas / {len(uniq)} headlines")
    return ids


def _run_cycle_grounded(n: int | None = None) -> list[int]:
    cfg = settings()["research"]
    n = n or cfg["topics_per_cycle"]
    pool = existing_titles()
    signals = gather_signals()
    today = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y-%m-%d")
    res = llm.complete("research_topics", prompts.RESEARCH_SYSTEM, prompts.RESEARCH_PROMPT.format(
        today=today, signals="\n".join(signals) or "(none gathered)", existing="\n".join(pool[:120]) or "(none)", n=n),
        grounded=True)
    items = res.data if isinstance(res.data, list) else res.data.get("topics", [])
    ids = []
    for it in items:
        if not it.get("title"):
            continue
        if is_duplicate(it["title"], it.get("subject", ""), pool):
            log.info("dup skipped: %s", it["title"])
            continue
        score, scores = rescore(it, pool, res.grounding)
        tid = db.ex("INSERT INTO topics(title,normalized,subject,category,angle,kind,scores_json,score,sensitivity,seed_sources_json) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (it["title"], normalize(it["title"]), it.get("subject"), it.get("category"), it.get("angle"),
                     "short" if it.get("format_fit") == "short" else "long", db.jdump(scores), score,
                     it.get("sensitivity", "low"), db.jdump(it.get("seed_sources", []))))
        pool.append(it["title"])
        ids.append(tid)
    db.event("info", "research", f"cycle added {len(ids)} candidates from {len(items)} ideas")
    return ids


def select(k: int | None = None) -> list[dict]:
    cfg = settings()["research"]
    k = k or cfg["produce_per_cycle"]
    rows = db.q("SELECT * FROM topics WHERE status='candidate' AND score>=? ORDER BY score DESC LIMIT ?",
                (cfg["min_score"], k))
    for r in rows:
        db.ex("UPDATE topics SET status='selected', updated_at=CURRENT_TIMESTAMP WHERE id=?", (r["id"],))
    return rows
