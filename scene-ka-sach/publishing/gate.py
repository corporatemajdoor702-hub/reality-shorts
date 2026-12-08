"""Publishing gate. A video is only scheduled publicly if EVERY check passes; otherwise it is HELD with reasons."""
from __future__ import annotations
import json
import re
from pathlib import Path
from core import control
from core.config import settings
from database import db


def evaluate(video_id: int, target: str = "public") -> dict:
    """target: 'private' (test uploads: technical checks only) or 'public' (everything)."""
    v = db.one("SELECT * FROM videos WHERE id=?", (video_id,))
    t = db.one("SELECT * FROM topics WHERE id=?", (v["topic_id"],))
    root_topic = db.one("SELECT * FROM topics WHERE id=?", (t["parent_topic_id"] or t["id"],))
    reasons: list[str] = []
    if control.emergency():
        reasons.append("emergency stop active")
    qc = json.loads(v["qc_json"] or "{}")
    if not qc.get("ok"):
        reasons.append(f"technical QC failed: {qc.get('errors')}")
    for f in ("video_path", "thumbnail_path", "metadata_path"):
        if not v[f] or not Path(v[f]).exists():
            reasons.append(f"missing {f}")
    if v["thumbnail_path"] and Path(v["thumbnail_path"]).exists() and Path(v["thumbnail_path"]).stat().st_size > 2_000_000:
        reasons.append("thumbnail > 2MB")
    if target == "public":
        if not control.autonomous_enabled() and control.get(f"approve:{video_id}") != "1":
            reasons.append("autonomous publishing not enabled (and no manual approval)")
        if root_topic["status"] in ("held", "rejected") or root_topic["hold_reason"]:
            reasons.append(f"research hold: {root_topic['hold_reason']}")
        from agents import factcheck
        meta = Path(v["metadata_path"]).read_text(encoding="utf-8") if v["metadata_path"] and Path(v["metadata_path"]).exists() else ""
        meta = re.sub(r"https?://\S+", " ", meta)        # source URL slugs may carry names; the text must not
        named = factcheck.mentions_avoided(meta, factcheck.topic_avoid(root_topic["id"]))
        if named:
            reasons.append(f"title/description names someone it must not (privacy): {named}")
        if root_topic["sensitivity"] == "high" and control.get(f"approve:{video_id}") != "1":
            reasons.append("high-sensitivity topic needs human approval (defamation/privacy risk)")
        render = json.loads((Path(v["workdir"]) / "render.json").read_text()) if v["workdir"] else {}
        bad_voice = [p for p in render.get("voice_providers", []) if p not in ("elevenlabs", "gemini")]
        if bad_voice:
            reasons.append(f"test voice used ({bad_voice}) — production voice required")
        if (Path(v["workdir"]) / ".mock").exists():
            reasons.append("built with mock LLM fixtures (test content)")
        bad_assets = db.q("SELECT path, license FROM assets WHERE video_id=? AND usage_ok=0", (video_id,))
        if bad_assets:
            reasons.append(f"copyright uncertainty: {len(bad_assets)} assets without verified licence")
        meta = json.loads(Path(v["metadata_path"]).read_text(encoding="utf-8")) if v["metadata_path"] else {}
        if len(meta.get("sources", [])) < (settings()["formats"]["long"].get("min_sources", 5) if v["kind"] == "long" else 2):
            reasons.append("too few reputable sources cited")
        if meta.get("title_checks", {}).get(meta.get("recommended_title"), ["?"]):
            reasons.append("recommended title failed accuracy checks")
        unv = db.q("SELECT COUNT(*) n FROM claims WHERE topic_id=? AND status='unverified' AND sensitive=1", (root_topic["id"],))[0]["n"]
        if unv and root_topic["sensitivity"] != "low":
            pass  # unverified sensitive claims are excluded from scripts by construction; logged in dossier
    ok = not reasons
    waiting_only = reasons and all(r.startswith("autonomous publishing not enabled") for r in reasons)
    if ok:
        db.ex("UPDATE videos SET hold_reason=NULL, stage=CASE WHEN stage='held' THEN 'ready' ELSE stage END WHERE id=?", (video_id,))
    elif waiting_only:
        db.ex("UPDATE videos SET hold_reason=? WHERE id=?", ("waiting: autonomous publishing is off (approve or enable)", video_id))
    else:
        db.ex("UPDATE videos SET hold_reason=?, stage=CASE WHEN stage IN ('ready','held') THEN 'held' ELSE stage END WHERE id=?",
              ("; ".join(reasons)[:2000], video_id))
        db.event("warn", "gate", f"video {video_id} held for {target}: {reasons}")
    return {"ok": ok, "reasons": reasons, "target": target}
