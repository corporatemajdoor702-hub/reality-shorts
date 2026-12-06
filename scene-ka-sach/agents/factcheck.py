"""Research dossier + verification gate.

Status rules (applied by code, not by the LLM):
  fact        -> confirmed if >=1 reachable reputable/official source (>=2 independent domains if sensitive)
  allegation  -> allegation_reported if >=min_sources_confirmed reputable domains report it, else unverified
  opinion     -> confirmed (as opinion) only if attributable to a reachable source
  speculation -> unverified (never usable as fact)
Topic verdict: ready | hold (needs review) | reject.
"""
from __future__ import annotations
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
    return "confirmed" if len(doms) >= need else "unverified"


def build_dossier(topic_id: int) -> dict:
    control.check("fact-check")
    t = db.one("SELECT * FROM topics WHERE id=?", (topic_id,))
    db.ex("UPDATE topics SET status='researching' WHERE id=?", (topic_id,))
    kind = t["kind"]
    res = llm.complete("dossier", prompts.DOSSIER_SYSTEM, prompts.DOSSIER_PROMPT.format(
        title=t["title"], subject=t["subject"], angle=t["angle"], kind=kind,
        min_claims=18 if kind == "long" else 6, max_claims=30 if kind == "long" else 10),
        grounded=True, ref=f"topic:{topic_id}")
    d = res.data
    db.ex("DELETE FROM sources WHERE claim_id IN (SELECT id FROM claims WHERE topic_id=?)", (topic_id,))
    db.ex("DELETE FROM claims WHERE topic_id=?", (topic_id,))
    for c in d.get("claims", []):
        checked = [{**s, "trust": trust_of(s.get("url", "")), "reachable": reachable(s.get("url", ""))}
                   for s in c.get("sources", []) if s.get("url", "").startswith("http")]
        status = classify(c, checked)
        cid = db.ex("INSERT INTO claims(topic_id,claim_key,claim,claim_type,sensitive,status) VALUES(?,?,?,?,?,?)",
                    (topic_id, c["key"], c["claim"], c.get("type", "fact"), int(bool(c.get("sensitive"))), status))
        for s in checked:
            db.ex("INSERT INTO sources(claim_id,url,publisher,published_date,evidence,reachable,trust) VALUES(?,?,?,?,?,?,?)",
                  (cid, s["url"], s.get("publisher"), s.get("date"), s.get("evidence"),
                   None if s["reachable"] is None else int(s["reachable"]), s["trust"]))
    verdict, reason = verdict_for(topic_id, d)
    new_status = {"ready": "researched", "hold": "held", "reject": "rejected"}[verdict]
    db.ex("UPDATE topics SET status=?, hold_reason=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
          (new_status, reason, topic_id))
    path = write_markdown(topic_id, d, verdict, reason)
    db.event("info" if verdict == "ready" else "warn", "factcheck", f"topic {topic_id}: {verdict} {reason or ''}", str(path))
    return {"verdict": verdict, "reason": reason, "dossier": d, "path": str(path)}


def verdict_for(topic_id: int, d: dict) -> tuple[str, str | None]:
    t = db.one("SELECT * FROM topics WHERE id=?", (topic_id,))
    claims = db.q("SELECT * FROM claims WHERE topic_id=?", (topic_id,))
    confirmed = [c for c in claims if c["status"] == "confirmed"]
    need = 10 if t["kind"] == "long" else 3
    if len(confirmed) < need:
        return "reject", f"insufficient research: {len(confirmed)} confirmed claims (< {need})"
    if any(p.get("public_figure") is False for p in d.get("people", [])) or d.get("privacy_flags"):
        flags = "; ".join(d.get("privacy_flags", [])) or "private individual involved"
        return "hold", f"privacy review: {flags}"
    if t["sensitivity"] == "high":
        return "hold", "high-sensitivity topic: human legal/editorial review required"
    alleg = [c for c in claims if c["claim_type"] == "allegation" and c["status"] == "allegation_reported"]
    if len(alleg) > max(3, len(confirmed) // 3):
        return "hold", "story leans on allegations — defamation review"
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
