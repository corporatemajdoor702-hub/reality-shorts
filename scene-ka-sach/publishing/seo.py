"""SEO + metadata assembly. The LLM proposes packaging; code enforces limits, accuracy and disclosures."""
from __future__ import annotations
import json
import re
from pathlib import Path
import yaml
from agents import factcheck, llm, prompts
from core.config import ROOT
from database import db

CLICKBAIT = ["exposed", "shocking", "you won't believe", "gone wrong", "100% real", "leaked", "sach saamne aaya"]
SENSITIVE_TERMS = ["arrest", "jail", "fraud", "scam", "divorce", "affair", "cheat", "dhokha", "case", "fir", "drugs",
                   "breakup", "pregnant", "death", "suicide", "harass", "abuse"]
DISCLOSURE = ("ℹ️ Disclosure: Is video ki narration AI voice se banayi gayi hai aur kuch visuals original AI/graphic "
              "illustrations hain. Saare facts public sources par based hain (neeche list). Allegations ko allegations "
              "ki tarah hi present kiya gaya hai — kisi par koi aarop sabit nahi mana gaya jab tak court ne faisla na diya ho. "
              "Galti dikhe toh comment karein, hum correction pin karenge.")


def playlists() -> dict:
    return yaml.safe_load((ROOT / "config" / "playlists.yaml").read_text(encoding="utf-8"))


def title_ok(title: str, claims_text: str) -> list[str]:
    errs = []
    t = title.lower()
    if len(title) > 100:
        errs.append("title > 100 chars")
    if any(c in t for c in CLICKBAIT):
        errs.append("clickbait wording")
    if sum(1 for w in title.split() if len(w) > 3 and w.isupper()) > 2:
        errs.append("too many ALL-CAPS words")
    for term in SENSITIVE_TERMS:
        if re.search(rf"\b{term}", t) and not re.search(rf"\b{term}", claims_text.lower()):
            errs.append(f"title uses sensitive term '{term}' not supported by verified claims")
    if "<" in title or ">" in title:
        errs.append("angle brackets not allowed")
    return errs


def fmt_ts(t: float) -> str:
    m, s = divmod(int(t), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def build(script: dict, render_meta: dict, topic: dict, out_dir: Path, video_id=None) -> dict:
    kind = script["kind"]
    claim_topic = topic["parent_topic_id"] or topic["id"]
    claims = factcheck.verified_claims(claim_topic)
    claims_text = "\n".join(c["claim"] for c in claims)
    narration = "\n".join(s["narration"] for s in script["scenes"])
    res = llm.complete(f"seo_{kind}", prompts.SEO_SYSTEM, prompts.SEO_PROMPT.format(
        kind=kind, narration=narration[:12000], claims="\n".join(f"{c['claim_key']}: {c['claim']}" for c in claims)),
        ref=f"topic:{topic['id']}")
    m = res.data
    titles = [t.strip() for t in m.get("titles", []) if t.strip()]
    ok_titles = [t for t in titles if not title_ok(t, claims_text)]
    if not ok_titles:
        raise RuntimeError(f"no acceptable title: {[(t, title_ok(t, claims_text)) for t in titles]}")
    idx = m.get("recommended_index", 0)
    rec = titles[idx] if idx < len(titles) and titles[idx] in ok_titles else ok_titles[0]
    if kind == "short" and "#shorts" not in rec.lower() and len(rec) <= 90:
        rec_upload = f"{rec} #Shorts"
    else:
        rec_upload = rec

    # sources actually cited in the script
    used = sorted({k for s in script["scenes"] for k in (s.get("claim_refs") or [])}, key=lambda k: int(k[1:]) if k[1:].isdigit() else 0)
    src_rows = db.q("SELECT DISTINCT s.url, s.publisher, s.published_date FROM sources s JOIN claims c ON c.id=s.claim_id "
                    f"WHERE c.topic_id=? AND c.claim_key IN ({','.join('?' * len(used)) or 'NULL'}) "
                    "AND c.status IN ('confirmed','allegation_reported') AND s.trust IN ('reputable','official')",
                    (claim_topic, *used))
    credits = [a["attribution"] for a in db.q("SELECT DISTINCT attribution FROM assets WHERE video_id IS ? AND attribution!=''", (video_id,))]

    pl = playlists()
    playlist = pl["_shorts"] if kind == "short" else pl.get(topic.get("category") or "", "Untold Stories")
    hashtags = [h if h.startswith("#") else f"#{h}" for h in m.get("hashtags", [])][:3]
    if kind == "short" and "#Shorts" not in hashtags:
        hashtags = ["#Shorts"] + hashtags[:2]

    def compose(rows):
        D = [m.get("description_hook", "").strip(), "", m.get("description_body", "").strip(), ""]
        if m.get("comment_question"):
            D += [m["comment_question"].strip(), ""]
        if render_meta.get("chapters") and len(render_meta["chapters"]) >= 3:
            D += ["⏱️ Chapters"] + [f"{fmt_ts(c['t'])} {c['title']}" for c in render_meta["chapters"]] + [""]
        notes = [n.strip() for n in (m.get("accuracy_notes") or []) if isinstance(n, str) and n.strip()][:5]
        if kind == "long":
            D += [" ".join(notes + ["This video does not cover rumours about anyone's personal life."]), ""]
        if m.get("sources_summary"):
            D += [f"Sources: {m['sources_summary'].strip()}", ""]
        D += ["📚 Sources / Receipts"] + [f"• {r['publisher'] or ''} ({r['published_date'] or 'n.d.'}): {r['url']}" for r in rows] + [""]
        if credits:
            D += ["🎞️ Clip & image credits"] + [f"• {c}" for c in credits]
            if any("Clip:" in c for c in credits):
                D += ["Clips are short excerpts used for commentary and news reporting; all rights with their owners."]
            D += [""]
        D += [DISCLOSURE, "", "🎬 SCENE KA SACH — Fame ke peeche ki story. Receipts ke saath.", "", " ".join(hashtags)]
        return "\n".join(D).replace("<", "‹").replace(">", "›")

    rows = src_rows[:25]
    desc = compose(rows)
    while len(desc.encode("utf-8")) > 4900 and len(rows) > 3:   # YouTube limit 5000 bytes
        rows = rows[:-1]
        desc = compose(rows) + "\n(Full source list: pinned comment)"

    tags, total = [], 0
    for t in m.get("tags", []) + m.get("keywords", []):
        t = t.strip().replace("<", "").replace(">", "")
        if t and t.lower() not in {x.lower() for x in tags} and total + len(t) + 3 <= 480:
            tags.append(t)
            total += len(t) + 3
    meta = {"title_variations": titles, "title_checks": {t: title_ok(t, claims_text) for t in titles},
            "recommended_title": rec, "upload_title": rec_upload, "description": desc, "keywords": m.get("keywords", []),
            "tags": tags, "hashtags": hashtags, "chapters": render_meta.get("chapters", []),
            "pinned_comment": m.get("pinned_comment", ""), "playlist": playlist,
            "sources": src_rows, "thumbnail_texts": m.get("thumbnail_texts", [])[:3],
            "thumbnail_photo_query": m.get("thumbnail_photo_query", topic.get("subject", ""))}
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / "metadata.json"
    p.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    meta["path"] = str(p)
    return meta
