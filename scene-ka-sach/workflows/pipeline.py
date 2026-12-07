"""End-to-end orchestration. Each step is idempotent and resumable from the DB state."""
from __future__ import annotations
import json
from pathlib import Path
from agents import factcheck, research_agent, script_agent
from core import control
from core.config import data, env, settings
from core.log import get
from database import db
from production import qc, renderer
from publishing import gate, scheduler, seo
from thumbnails import generator
from voiceovers import tts

log = get("pipeline")


def _workdir(topic_id: int, kind: str) -> Path:
    p = data("output") / f"topic_{topic_id:04d}" / kind
    p.mkdir(parents=True, exist_ok=True)
    return p


def research_cycle() -> dict:
    ids = research_agent.run_cycle()
    sel = research_agent.select()
    return {"candidates": len(ids), "selected": [s["id"] for s in sel]}


def produce_video(topic_id: int, kind: str | None = None, angle: str | None = None) -> int:
    """Script -> voice -> render -> QC -> SEO -> thumbnails -> gate. Returns videos.id."""
    control.check("production")
    t = db.one("SELECT * FROM topics WHERE id=?", (topic_id,))
    kind = kind or t["kind"]
    wd = _workdir(topic_id, kind)
    if (env("SSK_LLM_PROVIDER") or settings()["providers"]["llm"]) == "mock":
        (wd / ".mock").write_text("built from fixtures — never publish")
    vid = db.ex("INSERT INTO videos(topic_id,kind,workdir,stage) VALUES(?,?,?,'scripting')", (topic_id, kind, str(wd)))
    stage = "scripting"
    try:
        script, sp = script_agent.write(topic_id, kind, angle=angle, out_dir=wd)
        db.ex("UPDATE videos SET script_path=?, stage='voicing' WHERE id=?", (str(sp), vid))
        stage = "voicing"
        voice = tts.voice_script(script, wd)
        db.ex("UPDATE videos SET audio_path=?, stage='rendering' WHERE id=?", (str(wd / "audio"), vid))
        stage = "rendering"
        root = db.one("SELECT * FROM topics WHERE id=?", (t["parent_topic_id"],)) if t["parent_topic_id"] else t
        ctx = {"timeline": _timeline(t["parent_topic_id"] or topic_id),
               "subject": t["subject"] or root["subject"] or "", "title": root["title"] or ""}
        rm = renderer.render(script, voice, wd, vid, ctx)
        result = qc.check(rm["path"], kind, rm["expected_duration"])
        db.ex("UPDATE videos SET video_path=?, duration_s=?, qc_json=?, stage=? WHERE id=?",
              (rm["path"], result["info"].get("duration"), db.jdump(result), "packaging" if result["ok"] else "held", vid))
        if not result["ok"]:
            db.ex("UPDATE videos SET hold_reason=? WHERE id=?", (f"technical QC: {result['errors']}", vid))
            return vid
        stage = "packaging"
        meta = seo.build(script, rm, t, wd, vid)
        th = generator.make(meta["thumbnail_texts"] or [script.get("working_title", t["title"])],
                            meta.get("thumbnail_photo_query", ""), wd / "thumbnails", vid)
        if th.get("photo_attribution"):
            meta = seo.build(script, rm, t, wd, vid)  # rebuild so credits include the thumbnail photo
        from publishing.youtube import sha256
        db.ex("UPDATE videos SET metadata_path=?, thumbnail_path=?, content_hash=?, playlist=?, stage='ready', "
              "updated_at=CURRENT_TIMESTAMP WHERE id=?", (meta["path"], th["selected"], sha256(rm["path"]), meta["playlist"], vid))
        g = gate.evaluate(vid, "public")
        db.event("info", "pipeline", f"video {vid} ({kind}) ready; public gate: {'PASS' if g['ok'] else g['reasons']}")
        return vid
    except control.Stopped:
        raise
    except Exception as e:
        log.exception("production failed at %s", stage)
        db.ex("UPDATE videos SET stage='failed', hold_reason=? WHERE id=?", (f"{stage}: {e}"[:2000], vid))
        db.event("error", "pipeline", f"video {vid} failed at {stage}: {e}")
        from agents.llm import LLMRefused
        if isinstance(e, LLMRefused):  # the model won't write this topic: hold it, don't retry it every run
            db.ex("UPDATE topics SET status='held', hold_reason=? WHERE id=?", (f"model refused: {e}"[:500], topic_id))
        return vid


def _timeline(topic_id: int) -> list[dict]:
    p = data("research/dossiers") / f"topic_{topic_id:04d}.md"
    items = []
    if p.exists():
        sect = False
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.startswith("## Timeline"):
                sect = True
                continue
            if sect and line.startswith("## "):
                break
            if sect and line.startswith("- ") and ":" in line:
                d, ev = line[2:].split(":", 1)
                items.append({"date": d.strip(), "event": ev.split("(")[0].strip()[:60]})
    return items[-6:]


def produce_topic(topic_id: int, n_shorts: int | None = None) -> dict:
    """Dossier -> long video -> queue independent Short angles (child topics) -> produce the first few now."""
    r = settings()["research"]
    n_shorts = r["shorts_per_run"] if n_shorts is None else n_shorts
    t = db.one("SELECT * FROM topics WHERE id=?", (topic_id,))
    if t["status"] in ("selected", "candidate"):
        res = factcheck.build_dossier(topic_id)
        if res["verdict"] != "ready":
            return {"topic": topic_id, "verdict": res["verdict"], "reason": res["reason"]}
    out = {"topic": topic_id, "videos": []}
    if db.one("SELECT kind FROM topics WHERE id=?", (topic_id,))["kind"] == "short":
        vid = produce_video(topic_id, "short")  # downgraded at fact-check: only enough verified facts for a Short
        out["videos"].append(vid)
        if db.one("SELECT stage FROM videos WHERE id=?", (vid,))["stage"] != "failed":
            db.ex("UPDATE topics SET status='scripted' WHERE id=?", (topic_id,))
        return out
    long_id = produce_video(topic_id, "long")
    out["videos"].append(long_id)
    if db.one("SELECT stage FROM videos WHERE id=?", (long_id,))["stage"] == "failed":
        return out  # topic stays 'researched' (retry later) or 'held' (model refused)
    db.ex("UPDATE topics SET status='scripted' WHERE id=?", (topic_id,))
    script_path = db.one("SELECT script_path FROM videos WHERE id=?", (long_id,))["script_path"]
    ideas = json.loads(Path(script_path).read_text(encoding="utf-8")).get("shorts_ideas", []) if script_path else []
    for angle in ideas[:r["shorts_per_topic"]]:
        db.ex("INSERT INTO topics(title,normalized,subject,category,angle,kind,parent_topic_id,score,sensitivity,status) "
              "VALUES(?,?,?,?,?,'short',?,?,?,'researched')",
              (f"{t['title']} — Short: {angle[:60]}", angle.lower(), t["subject"], t["category"], angle, topic_id,
               t["score"], t["sensitivity"]))
    out["videos"] += produce_pending_shorts(n_shorts)
    return out


def produce_pending_shorts(n: int) -> list[int]:
    """Produce queued Short angles (child topics) that have no video yet."""
    rows = db.q("SELECT t.* FROM topics t WHERE t.kind='short' AND t.parent_topic_id IS NOT NULL AND t.status='researched' "
                "AND NOT EXISTS (SELECT 1 FROM videos v WHERE v.topic_id=t.id) ORDER BY t.id LIMIT ?", (n,))
    made = []
    for row in rows:
        made.append(produce_video(row["id"], "short", angle=row["angle"]))
        db.ex("UPDATE topics SET status='scripted' WHERE id=?", (row["id"],))
    return made


def publish_due(private_test: bool = False) -> list[dict]:
    """Schedule ready videos into calendar slots. Public scheduling only when the gate passes."""
    control.check("publishing")
    results = []
    # long videos first (the daily quota fits ~6 uploads; the long one matters most for watch hours), then Shorts
    # with real clips, then the rest, oldest first
    for v in db.q("SELECT * FROM videos WHERE stage IN ('ready','held') AND youtube_id IS NULL "
                  "ORDER BY kind='long' DESC, EXISTS(SELECT 1 FROM assets a WHERE a.video_id=videos.id "
                  "AND a.origin='youtube_excerpt') DESC, id"):
        # rendered files live only for one CI run; a video not uploaded in its own run cannot be uploaded later
        wd = Path(v["workdir"] or "")
        if not v["video_path"] or not Path(v["video_path"]).exists() or not (wd / "render.json").exists():
            db.ex("UPDATE videos SET stage='expired', hold_reason=COALESCE(hold_reason,'')||' | files gone (earlier run)' "
                  "WHERE id=?", (v["id"],))
            continue
        try:
            results.append(_publish_one(v, private_test))
        except Exception as e:  # one bad video must not stop the others
            log.exception("publishing video %s failed", v["id"])
            results.append({"video": v["id"], "error": str(e)[:300]})
    return results


def _publish_one(v, private_test: bool) -> dict:
    from publishing import youtube
    target = "private" if private_test else "public"
    g = gate.evaluate(v["id"], target)
    if not g["ok"]:
        return {"video": v["id"], "held": g["reasons"]}
    if private_test:
        yid = youtube.upload(v["id"], None, "private")
        return {"video": v["id"], "youtube_id": yid, "privacy": "private"}
    slot = scheduler.next_slot(v["kind"])
    if not slot:
        return {"video": v["id"], "held": ["no free calendar slot in the next 4 weeks"]}
    yid = youtube.upload(v["id"], slot)
    db.ex("UPDATE videos SET stage='scheduled' WHERE id=?", (v["id"],))
    res = {"video": v["id"], "youtube_id": yid, "publish_at": scheduler.to_ist(slot)}
    if v["kind"] == "short":
        try:
            from publishing import instagram
            res["instagram"] = instagram.queue(v["id"], slot)
        except Exception as e:  # Instagram trouble must never block YouTube
            log.warning("instagram queue failed for %s: %s", v["id"], e)
            res["instagram"] = {"error": str(e)[:300]}
    return res
