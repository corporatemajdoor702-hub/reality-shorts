"""Research dossier + verification gate.

Status rules (applied by code, not by the LLM):
  fact        -> confirmed if >=1 reachable reputable/official source (>=2 independent domains if sensitive)
  allegation  -> allegation_reported if >=min_sources_confirmed reputable domains report it, else unverified
  opinion     -> confirmed (as opinion) only if attributable to a reachable source
  speculation -> unverified (never usable as fact)
Topic verdict: ready | hold (needs review) | reject.
"""
from __future__ import annotations
import json
import re
from pathlib import Path
from agents import llm, prompts
from agents.textutil import domain
from core import control
from core.config import data, env, settings
from core.http import request
from core.log import get
from database import db

log = get("factcheck")
OFFICIAL_HINTS = ("gov.in", "sansad.in", "bse", "nse", "mca.gov.in", "colorstv", "jiocinema", "jiohotstar",
                  "mtv.in", "netflix.com", "primevideo", "sonyliv", "youtube.com/@", "instagram.com/")


def trust_of(url: str) -> str:
    cfg = settings()["research"]
    d = domain(url)
    if any(d.endswith(x) for x in cfg["low_trust_domains"]):
        return "low"
    from agents import social
    if url in social.OWN:  # the person's own YouTube video: primary source for what they said/did on camera
        return "official"
    if any(h in url for h in OFFICIAL_HINTS):
        return "official"
    if any(d.endswith(x) for x in cfg["reputable_domains"]):
        return "reputable"
    return "unknown"


def reachable(url: str) -> bool | None:
    if env("SSK_OFFLINE") == "1":
        return None
    try:
        r = request("GET", url, retries=1, timeout=20, headers={"User-Agent": "Mozilla/5.0 (research-bot)"},
                    allow_redirects=True, stream=True)
        r.close()
        return r.status_code < 400
    except Exception:
        return False


def classify(claim: dict, checked_sources: list[dict]) -> str:
    cfg = settings()["research"]
    good = [s for s in checked_sources if s["trust"] in ("reputable", "official") and s["reachable"] is not False]
    doms = {domain(s["url"]) for s in good}
    t = claim.get("type", "fact")
    if t == "speculation":
        return "unverified"
    if t == "allegation":
        return "allegation_reported" if len(doms) >= cfg["min_sources_confirmed"] else "unverified"
    need = cfg["min_sources_confirmed"] if claim.get("sensitive") else 1
    doms = {d for d in doms if not d.endswith("wikipedia.org")}  # wikipedia = context only, never proof
    if len(doms) >= need:
        return "confirmed"
    if not claim.get("sensitive") and t == "fact":
        # corroboration by independent ordinary news sites whose text was verified (never low-trust/social)
        other = {domain(s["url"]) for s in checked_sources if s["trust"] == "unknown" and s["reachable"] is True}
        if len(other | doms) >= cfg.get("min_independent_unknown", 2):
            return "confirmed"
    return "unverified"


def build_dossier(topic_id: int) -> dict:
    control.check("fact-check")
    t = db.one("SELECT * FROM topics WHERE id=?", (topic_id,))
    db.ex("UPDATE topics SET status='researching' WHERE id=?", (topic_id,))
    kind = t["kind"]
    from agents.research_agent import mark_grounding_unavailable, research_mode
    pre_checked = False
    if research_mode() == "rss":
        d, pre_checked = rss_dossier(t), True
    else:
        try:
            res = llm.complete("dossier", prompts.DOSSIER_SYSTEM, prompts.DOSSIER_PROMPT.format(
                title=t["title"], subject=t["subject"], angle=t["angle"], kind=kind,
                min_claims=18 if kind == "long" else 6, max_claims=30 if kind == "long" else 10),
                grounded=True, ref=f"topic:{topic_id}")
            d = res.data
        except llm.LLMError as e:
            if "429" not in str(e):
                raise
            mark_grounding_unavailable()
            d, pre_checked = rss_dossier(t), True
    db.ex("DELETE FROM sources WHERE claim_id IN (SELECT id FROM claims WHERE topic_id=?)", (topic_id,))
    db.ex("DELETE FROM claims WHERE topic_id=?", (topic_id,))
    for c in d.get("claims", []):
        checked = [{**s, "trust": trust_of(s.get("url", "")), "reachable": True if pre_checked else reachable(s.get("url", ""))}
                   for s in c.get("sources", []) if s.get("url", "").startswith("http")]
        status = classify(c, checked)
        cid = db.ex("INSERT INTO claims(topic_id,claim_key,claim,claim_type,sensitive,status) VALUES(?,?,?,?,?,?)",
                    (topic_id, c["key"], c["claim"], c.get("type", "fact"), int(bool(c.get("sensitive"))), status))
        for s in checked:
            db.ex("INSERT INTO sources(claim_id,url,publisher,published_date,evidence,reachable,trust) VALUES(?,?,?,?,?,?,?)",
                  (cid, s["url"], s.get("publisher"), s.get("date"), s.get("evidence"),
                   None if s["reachable"] is None else int(s["reachable"]), s["trust"]))
    avoid = avoid_terms(d)
    db.ex("UPDATE topics SET avoid_json=? WHERE id=?", (json.dumps(avoid, ensure_ascii=False), topic_id))
    for c in db.q("SELECT id, claim FROM claims WHERE topic_id=?", (topic_id,)):
        if mentions_avoided(c["claim"], avoid):         # never usable: names a minor / private person / health detail
            db.ex("UPDATE claims SET status='excluded', notes='privacy: mentions an avoided name' WHERE id=?", (c["id"],))
    verdict, reason = verdict_for(topic_id, d)
    new_status = {"ready": "researched", "hold": "held", "reject": "rejected"}[verdict]
    # a 'ready' verdict's note (e.g. "short only: ...") is information, not a hold: the gate holds on hold_reason
    db.ex("UPDATE topics SET status=?, hold_reason=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
          (new_status, None if verdict == "ready" else reason, topic_id))
    path = write_markdown(topic_id, d, verdict, reason)
    db.event("info" if verdict == "ready" else "warn", "factcheck", f"topic {topic_id}: {verdict} {reason or ''}", str(path))
    return {"verdict": verdict, "reason": reason, "dossier": d, "path": str(path)}


def rss_dossier(t: dict) -> dict:
    """Dossier from downloaded articles; every source keeps only quotes verified verbatim in the article text."""
    from agents import news
    long = t["kind"] == "long"
    seeds = json.loads(t["seed_sources_json"] or "[]")
    seeds = [s if isinstance(s, dict) else {"url": s, "title": "", "publisher": "", "date": ""} for s in seeds]
    from agents import social
    from production.excerpts import channel_matches
    found = news.search(t.get("search_query") or t["subject"] or t["title"], days=365 * 3, limit=25)
    # the person's own recent videos first (their words, verbatim transcript), then trend seeds and articles
    own = social.own_videos(t["subject"] or "", t["title"], limit=2 if long else 1)
    own += social.show_videos(t["subject"] or "", t["title"], limit=2 if long else 1)   # what actually aired
    arts, doms = list(own), {f"yt:{a['publisher']}" for a in own}
    for a in seeds + found:
        if len(arts) >= (9 if long else 5):
            break
        if not a["url"].startswith("http") or trust_of(a["url"]) == "low":
            continue
        if "youtube.com/watch" in a["url"] or "youtu.be/" in a["url"]:
            v = social.yt_source(a["url"])
            if not v or not v["has_transcript"] or f"yt:YouTube: {v['channel']}" in doms:
                continue
            if channel_matches(t["subject"] or "", v["channel"]):
                social.OWN.add(v["url"])
            doms.add(f"yt:YouTube: {v['channel']}")
            arts.append({"url": v["url"], "title": v["title"], "publisher": f"YouTube: {v['channel']}",
                         "date": v["date"], "text": v["text"]})
            continue
        dm = domain(a["url"])
        if dm in doms:
            continue
        text = news.article_text(a["url"])
        news.polite_pause()
        if len(text) < 600:
            continue
        doms.add(dm)
        arts.append({**a, "text": text})
    if len(arts) < (3 if long else 2):
        return {"summary": "", "claims": [], "timeline": [], "people": [], "privacy_flags": [],
                "open_questions": [f"only {len(arts)} readable articles found"]}
    src_txt = "\n\n".join(f"[{i + 1}] {a['publisher'] or domain(a['url'])} | {a['date']} | {a['url']}\n{a['text'][:5000]}"
                           for i, a in enumerate(arts))
    res = llm.complete("dossier_rss", prompts.DOSSIER_SYSTEM, prompts.RSS_DOSSIER_PROMPT.format(
        title=t["title"], subject=t["subject"], angle=t["angle"], kind=t["kind"],
        min_claims=16 if long else 6, max_claims=28 if long else 10, sources=src_txt), ref=f"topic:{t['id']}")
    d = res.data
    dropped = 0
    for c in d.get("claims", []):
        srcs = []
        for ev in c.get("evidence", []):
            i = ev.get("source")
            if isinstance(i, int) and 0 < i <= len(arts) and news.quote_in(ev.get("quote", ""), arts[i - 1]["text"]):
                a = arts[i - 1]
                srcs.append({"url": a["url"], "publisher": a["publisher"] or domain(a["url"]), "date": a["date"],
                             "evidence": ev["quote"]})
            else:
                dropped += 1
        c["sources"] = srcs
    d.setdefault("open_questions", []).append(f"{dropped} evidence quotes failed verbatim verification and were discarded")
    return d


def avoid_terms(d: dict) -> list[str]:
    """Names/words the video must not mention (minors, private individuals, health, addresses), plus every
    person the dossier marks as not a public figure."""
    terms = [str(x).strip() for x in (d.get("avoid") or []) if str(x).strip()]
    terms += [p["name"].strip() for p in d.get("people", []) if p.get("public_figure") is False and p.get("name")]
    return list(dict.fromkeys(t for t in terms if len(t) >= 3))


def mentions_avoided(text: str, avoid: list[str]) -> list[str]:
    low = (text or "").lower()
    return [a for a in avoid if re.search(rf"(?<!\w){re.escape(a.lower())}(?!\w)", low)]


def topic_avoid(topic_id: int) -> list[str]:
    t = db.one("SELECT avoid_json, parent_topic_id FROM topics WHERE id=?", (topic_id,))
    if t and t["parent_topic_id"]:
        return topic_avoid(t["parent_topic_id"])
    try:
        return json.loads(t["avoid_json"] or "[]") if t else []
    except (ValueError, TypeError):
        return []


def verdict_for(topic_id: int, d: dict) -> tuple[str, str | None]:
    t = db.one("SELECT * FROM topics WHERE id=?", (topic_id,))
    claims = db.q("SELECT * FROM claims WHERE topic_id=?", (topic_id,))
    confirmed = [c for c in claims if c["status"] == "confirmed"]
    fl = settings()["formats"]["long"]
    need = fl.get("min_claims", 10) if t["kind"] == "long" else 3
    min_src = fl.get("min_sources", 5)
    # the publish gate needs >= 5 distinct reputable/official sources in a long video's description:
    # predict that here so a thinly-sourced story becomes a Short instead of a long video that gets held
    reputable = db.one("SELECT COUNT(DISTINCT s.url) n FROM sources s JOIN claims c ON c.id=s.claim_id "
                       "WHERE c.topic_id=? AND c.status IN ('confirmed','allegation_reported') "
                       "AND s.trust IN ('reputable','official')", (topic_id,))["n"]
    thin = t["kind"] == "long" and len(confirmed) >= need and reputable < min_src
    short_only = (t["kind"] == "long" and t["parent_topic_id"] is None
                  and (3 <= len(confirmed) < need or thin) and reputable >= 2)
    if thin and not short_only:
        return "reject", f"insufficient research: {reputable} reputable/official sources (Short needs 2, long {min_src})"
    if len(confirmed) < need and not short_only:
        return "reject", f"insufficient research: {len(confirmed)} confirmed claims (< {need})"
    # Privacy: a story that is ABOUT a minor / private person / health / address is held. People who only appear
    # around the story are listed in "avoid": claims naming them are excluded and the script may not name them.
    avoid = avoid_terms(d)
    private = [p.get("name", "") for p in d.get("people", []) if p.get("public_figure") is False]
    uncovered = [n for n in private if not mentions_avoided(n, avoid)]
    if uncovered or d.get("privacy_flags"):
        flags = "; ".join(d.get("privacy_flags", [])) or f"private individual involved: {', '.join(uncovered)}"
        return "hold", f"privacy review: {flags}"
    if t["sensitivity"] == "high":
        return "hold", "high-sensitivity topic: human legal/editorial review required"
    alleg = [c for c in claims if c["claim_type"] == "allegation" and c["status"] == "allegation_reported"]
    if len(alleg) > max(3, len(confirmed) // 3):
        return "hold", "story leans on allegations — defamation review"
    if short_only:
        # enough verified facts for a 40-60 s Short, not for 8-12 min: make it a Short instead of dropping it
        db.ex("UPDATE topics SET kind='short' WHERE id=?", (topic_id,))
        return "ready", (f"short only: {reputable} reputable sources (long needs {min_src})" if thin
                         else f"short only: {len(confirmed)} confirmed claims (long needs {need})")
    return "ready", None


def write_markdown(topic_id: int, d: dict, verdict: str, reason: str | None) -> Path:
    t = db.one("SELECT * FROM topics WHERE id=?", (topic_id,))
    out = data("research/dossiers") / f"topic_{topic_id:04d}.md"
    L = [f"# Research dossier — {t['title']}", "", f"- Subject: {t['subject']}", f"- Angle: {t['angle']}",
         f"- Verdict: **{verdict.upper()}** {reason or ''}", "", "## Summary", d.get("summary", ""), "",
         "## Claims", "", "| Key | Claim | Type | Status | Sources |", "|---|---|---|---|---|"]
    for c in db.q("SELECT * FROM claims WHERE topic_id=? ORDER BY id", (topic_id,)):
        srcs = db.q("SELECT * FROM sources WHERE claim_id=?", (c["id"],))
        s = "<br>".join(f"[{x['publisher'] or domain(x['url'])}]({x['url']}) {x['published_date'] or ''} ({x['trust']}"
                        f"{', unreachable' if x['reachable'] == 0 else ''})" for x in srcs)
        L.append(f"| {c['claim_key']} | {c['claim'].replace('|', '/')} | {c['claim_type']} | {c['status']} | {s} |")
    L += ["", "## Evidence notes"]
    for c in db.q("SELECT * FROM claims WHERE topic_id=? ORDER BY id", (topic_id,)):
        for x in db.q("SELECT * FROM sources WHERE claim_id=?", (c["id"],)):
            if x["evidence"]:
                L.append(f"- **{c['claim_key']}** — {x['evidence']} ({x['url']})")
    L += ["", "## Timeline"] + [f"- {e.get('date')}: {e.get('event')} ({e.get('claim_key', '')})" for e in d.get("timeline", [])]
    L += ["", "## Open questions (NOT to be stated as fact)"] + [f"- {q}" for q in d.get("open_questions", [])]
    out.write_text("\n".join(L), encoding="utf-8")
    return out


def verified_claims(topic_id: int) -> list[dict]:
    return db.q("SELECT claim_key, claim, claim_type, status FROM claims WHERE topic_id=? "
                "AND status IN ('confirmed','allegation_reported') ORDER BY id", (topic_id,))
