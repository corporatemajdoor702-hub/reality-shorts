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


def run_cycle(n: int | None = None) -> list[int]:
    control.check("research cycle")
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
