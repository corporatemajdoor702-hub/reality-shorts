"""Hinglish script generation with automatic quality validation + revision loop."""
from __future__ import annotations
import json
import re
from pathlib import Path
from agents import factcheck, llm, prompts
from agents.textutil import similarity, words
from core import control
from core.config import data, settings
from core.log import get
from database import db

log = get("script")
BANNED = ["namaste dosto", "aaj ki video mein", "chaliye shuru karte", "you won't believe", "shocking",
          "aap yakeen nahi karenge", "is video ko end tak", "like share subscribe"]
HEDGES = ["aarop", "allegedly", "reportedly", "reports ke", "kehna", "claim", "dawa", "mutabik", "kaha tha",
          "kaha ki", "according", "allegation", "aaroop", "ilzaam"]
VISUAL_TYPES = {"title_card", "text_reveal", "timeline", "quote_card", "stat_card", "photo", "stock", "map",
                "split_compare", "documentary_bg", "clip"}


def long_minutes(n_claims: int | None = None) -> list[float]:
    """Full length with enough verified facts, compact (shorter, not padded) with fewer."""
    f = settings()["formats"]["long"]
    if n_claims is not None and n_claims < f.get("full_claims", 10):
        return f.get("compact_minutes", f["target_minutes"])
    return f["target_minutes"]


def target_words(kind: str, n_claims: int | None = None) -> tuple[int, str]:
    f = settings()["formats"][kind]
    if kind == "long":
        mins = sum(long_minutes(n_claims)) / 2
        return int(mins * f["words_per_minute"]), f"{mins:.0f} minutes"
    secs = sum(f["target_seconds"]) / 2
    return int(secs / 60 * f["words_per_minute"]), f"{secs:.0f} seconds"


def recent_openings(n: int = 12) -> list[str]:
    outs = []
    for r in db.q("SELECT script_path FROM videos WHERE script_path IS NOT NULL ORDER BY id DESC LIMIT ?", (n,)):
        try:
            s = json.loads(Path(r["script_path"]).read_text(encoding="utf-8"))
            outs.append(s["scenes"][0]["narration"][:160])
        except Exception:
            pass
    return outs


def validate(script: dict, kind: str, claims: list[dict], openings: list[str], avoid: list[str] | None = None) -> list[str]:
    errs: list[str] = []
    scenes = script.get("scenes") or []
    if not scenes:
        return ["no scenes"]
    keys = {c["claim_key"] for c in claims}
    alleg = {c["claim_key"] for c in claims if c["claim_type"] == "allegation"}
    total = sum(words(s.get("narration", "")) for s in scenes)
    tw, _ = target_words(kind, len(claims))
    lo, hi = (0.8, 1.25) if kind == "long" else (0.75, 1.2)
    f = settings()["formats"][kind]
    if kind == "long":
        lm = long_minutes(len(claims))
        mn, mx = lm[0] * f["words_per_minute"] * 0.97, lm[1] * f["words_per_minute"]
    else:
        mn, mx = f["target_seconds"][0] / 60 * f["words_per_minute"], f["target_seconds"][1] / 60 * f["words_per_minute"]
    if not (min(mn, tw * lo) <= total <= max(mx, tw * hi)):
        errs.append(f"length {total} words outside target ({int(mn)}-{int(mx)})")
    cited = 0
    for s in scenes:
        n = s.get("n", "?")
        text = s.get("narration", "").lower()
        refs = set(s.get("claim_refs") or [])
        if refs - keys:
            errs.append(f"scene {n}: cites unknown/unverified claims {sorted(refs - keys)}")
        if refs:
            cited += 1
        if refs & alleg and not any(h in text for h in HEDGES):
            errs.append(f"scene {n}: uses allegation {sorted(refs & alleg)} without attribution wording")
        hit = factcheck.mentions_avoided(f"{s.get('narration', '')} {s.get('on_screen_text') or ''}", avoid or [])
        if hit:
            errs.append(f"scene {n}: must not mention {hit} (privacy: minor / private person / health / address)")
        for b in BANNED:
            if b in text:
                errs.append(f"scene {n}: banned phrase '{b}'")
        vt = (s.get("visual") or {}).get("type")
        if vt not in VISUAL_TYPES:
            errs.append(f"scene {n}: unknown visual type {vt}")
        if len((s.get("on_screen_text") or "").split()) > 7:
            errs.append(f"scene {n}: on_screen_text too long")
    if cited / len(scenes) < (0.6 if kind == "long" else 0.5):
        errs.append(f"only {cited}/{len(scenes)} scenes are backed by claims")
    if sum(len(re.findall(r"\bdosto\b", s.get("narration", "").lower())) for s in scenes) > 1:
        errs.append("'dosto' used more than once")
    first = scenes[0].get("narration", "")
    for o in openings:
        if similarity(first[:160], o) > 0.55:
            errs.append("opening too similar to a previous video")
            break
    # visual variety: no type more than 40% of scenes (avoid slideshow feel)
    from collections import Counter
    if kind == "long" and len(scenes) >= 8:
        top, cnt = Counter((s.get("visual") or {}).get("type") for s in scenes).most_common(1)[0]
        if cnt / len(scenes) > 0.4:
            errs.append(f"visual type '{top}' used in {cnt}/{len(scenes)} scenes — add variety")
    return errs


def write(topic_id: int, kind: str | None = None, angle: str | None = None, out_dir: Path | None = None,
          max_revisions: int = 2) -> tuple[dict, Path]:
    control.check("scriptwriting")
    t = db.one("SELECT * FROM topics WHERE id=?", (topic_id,))
    kind = kind or t["kind"]
    claims = factcheck.verified_claims(t["parent_topic_id"] or topic_id)
    if not claims:
        raise RuntimeError(f"topic {topic_id} has no verified claims — run fact-check first")
    dossier_md = data("research/dossiers") / f"topic_{(t['parent_topic_id'] or topic_id):04d}.md"
    timeline = "\n".join(l for l in dossier_md.read_text(encoding="utf-8").splitlines()
                         if l.startswith("- ") and ":" in l[:16]) if dossier_md.exists() else ""
    tw, desc = target_words(kind, len(claims))
    openings = recent_openings()
    # NOTE: the bracket form "C1 [fact/confirmed]: ..." trips Gemini's PROHIBITED_CONTENT prompt filter (verified
    # by workflows/diag_refusal.py); plain-word labels do not.
    def label(c):
        if c["claim_type"] == "allegation":
            return "reported allegation - attribute it"
        return f"verified {c['claim_type']}"
    claims_txt = "\n".join(f"{c['claim_key']} ({label(c)}): {c['claim']}" for c in claims)
    extra = f"SHORT ANGLE (must be independent of the long video): {angle}" if angle else ""
    avoid = factcheck.topic_avoid(topic_id)
    if avoid:
        extra += ("\nPRIVACY: never name or refer to these (minors / private people / health / addresses): "
                  + ", ".join(avoid))
    feedback = ""
    for attempt in range(max_revisions + 1):
        prompt = prompts.SCRIPT_PROMPT.format(
            kind="LONG-FORM documentary" if kind == "long" else "YouTube SHORT (vertical)",
            title=t["title"], angle=angle or t["angle"], target_words=tw, target_desc=desc,
            structure=prompts.LONG_STRUCTURE if kind == "long" else prompts.SHORT_STRUCTURE, extra=extra,
            claims=claims_txt, timeline=timeline or "(see claims)", openings="\n".join(openings) or "(none)")
        if feedback:
            prompt += f"\n\nYOUR PREVIOUS DRAFT FAILED REVIEW. Fix ALL of these:\n{feedback}"
        res = llm.complete(f"script_{kind}", prompts.SCRIPT_SYSTEM, prompt, ref=f"topic:{topic_id}")
        script = res.data
        errs = validate(script, kind, claims, openings, avoid)
        if not errs:
            break
        feedback = "\n".join(f"- {e}" for e in errs)
        log.warning("script topic %s attempt %d issues: %s", topic_id, attempt + 1, errs)
    else:
        db.ex("UPDATE topics SET status='held', hold_reason=? WHERE id=?", (f"script QC failed: {feedback[:500]}", topic_id))
        raise RuntimeError(f"script failed QC: {feedback}")
    script["kind"] = kind
    script["topic_id"] = topic_id
    script["word_count"] = sum(words(s["narration"]) for s in script["scenes"])
    out_dir = out_dir or (data("output") / f"topic_{topic_id:04d}" / kind)
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / "script.json"
    p.write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "script.md").write_text(to_markdown(script), encoding="utf-8")
    return script, p


def to_markdown(s: dict) -> str:
    L = [f"# {s.get('working_title')}  ({s['kind']}, {s['word_count']} words)", ""]
    for sc in s["scenes"]:
        v = sc.get("visual", {})
        L += [f"## Scene {sc['n']} — {sc['section']}", f"**Narration:** {sc['narration']}", "",
              f"- Visual: `{v.get('type')}` {v.get('query') or v.get('text') or ''}",
              f"- On-screen: {sc.get('on_screen_text', '')}", f"- Music: {sc.get('music_mood')} | SFX: {sc.get('sfx')}",
              f"- Claims: {', '.join(sc.get('claim_refs') or []) or '—'}", ""]
    return "\n".join(L)


def split_subtitles(text: str, max_chars: int = 42) -> list[str]:
    """Split narration into subtitle chunks at punctuation, then by length."""
    parts = [p.strip() for p in re.split(r"(?<=[.!?…,;—])\s+", text) if p.strip()]
    out = []
    for p in parts:
        cur = ""
        for w in p.split():
            if len(cur) + len(w) + 1 > max_chars and cur:
                out.append(cur)
                cur = w
            else:
                cur = f"{cur} {w}".strip()
        if cur:
            out.append(cur)
    return out
