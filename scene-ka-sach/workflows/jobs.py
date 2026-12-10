"""Named jobs used by the CLI, the dashboard API, n8n and the built-in daemon. One job runs at a time."""
from __future__ import annotations
import sqlite3
import threading
import traceback
from datetime import datetime
from core import control
from core.config import ROOT, db_path, env
from core.log import get
from database import db

log = get("jobs")
LOCK = threading.Lock()
BUFFER = {"long": 2, "short": 6}   # keep this many produced-but-unpublished videos ready


def research():
    from workflows import pipeline
    return pipeline.research_cycle()


def _names(subject: str | None) -> set[str]:
    import re
    from agents.textutil import normalize
    return {normalize(x) for x in re.split(r"[,/(&]| and | aur ", subject or "") if len(normalize(x)) >= 4}


def repeat_of_recent(topic_id: int) -> str | None:
    """A long video on the same person in the last 3 days, or on a near-identical story in the last 14 days."""
    from agents.textutil import similarity
    t = db.one("SELECT title, subject FROM topics WHERE id=?", (topic_id,))
    recent = db.q("SELECT v.id, v.created_at, tt.title, tt.subject FROM videos v JOIN topics tt ON tt.id=v.topic_id "
                  "WHERE v.kind='long' AND v.stage NOT IN ('failed','expired') AND v.topic_id!=? "
                  "AND v.created_at >= datetime('now','-14 days')", (topic_id,))
    for r in recent:
        if similarity(t["title"] or "", r["title"] or "") >= 0.55:
            return f"repeat: same story as long video {r['id']}"
        same_person = bool(_names(t["subject"]) & _names(r["subject"]))
        if same_person and db.one("SELECT ? >= datetime('now','-3 days') ok", (r["created_at"],))["ok"]:
            return f"repeat: long video {r['id']} on {t['subject']} in the last 3 days"
    return None


def produce_next(prefer: str = "long"):
    """prefer='long': new topic package (long + first Shorts). prefer='short': queued Short angles only."""
    from core.config import settings
    from workflows import pipeline
    n = settings()["research"]["shorts_per_run"]
    if prefer == "short":
        made = pipeline.produce_pending_shorts(n)
        return {"shorts": made} if made else {"skipped": "no queued Short angles"}
    # a topic whose long video failed (e.g. API hiccup while scripting) goes back to 'researched' for a retry
    db.ex("UPDATE topics SET status='researched', updated_at=CURRENT_TIMESTAMP WHERE status='scripted' "
          "AND parent_topic_id IS NULL AND kind='long' AND NOT EXISTS (SELECT 1 FROM videos v WHERE v.topic_id=topics.id "
          "AND v.kind='long' AND v.stage!='failed')")
    if not control.get("refusal_retry_v2"):  # once: topics refused before model fallback existed get another try
        db.ex("UPDATE topics SET status='researched' WHERE status='held' AND hold_reason LIKE 'model refused%'")
        control.set("refusal_retry_v2", "done")
    if not control.get("short_only_unhold_v1"):  # once: 'short only' notes were wrongly stored as hold reasons
        db.ex("UPDATE topics SET hold_reason=NULL WHERE status IN ('researched','scripted') AND hold_reason LIKE 'short only:%'")
        control.set("short_only_unhold_v1", "done")
    if not control.get("privacy_avoid_v1"):  # once: people around a story used to hold it; now they're just avoided
        db.ex("UPDATE topics SET status='selected', hold_reason=NULL WHERE status='held' AND parent_topic_id IS NULL "
              "AND hold_reason LIKE 'privacy review%' AND created_at >= datetime('now','-5 days')")
        control.set("privacy_avoid_v1", "done")
    min_score = settings()["research"]["min_score"]
    made, res = [], {}
    for _ in range(5):  # a topic can be rejected/held at fact-check: try the next one
        # resume a topic whose dossier already passed (e.g. scripting failed last run), else the next selected one
        t = (db.one("SELECT id FROM topics WHERE status='researched' AND parent_topic_id IS NULL "
                    "AND updated_at >= datetime('now','-7 days') ORDER BY score DESC LIMIT 1")
             or db.one("SELECT id FROM topics WHERE status='selected' AND parent_topic_id IS NULL ORDER BY score DESC LIMIT 1")
             # selected ones exhausted: next-best fresh candidate from recent research
             or db.one("SELECT id FROM topics WHERE status='candidate' AND parent_topic_id IS NULL AND score>=? "
                       "AND created_at >= datetime('now','-3 days') ORDER BY score DESC LIMIT 1", (min_score,)))
        if not t:
            break
        rep = repeat_of_recent(t["id"])
        if rep:   # same story / same person as a recent long video: viewers would see the same video twice
            db.ex("UPDATE topics SET status='skipped', hold_reason=? WHERE id=?", (rep, t["id"]))
            log.info("topic %s skipped: %s", t["id"], rep)
            continue
        try:
            res = pipeline.produce_topic(t["id"])
        except Exception as e:  # e.g. Gemini daily allowance spent during the dossier: stop cleanly, retry next run
            log.warning("topic %s not produced: %s", t["id"], e)
            db.ex("UPDATE topics SET status='selected' WHERE id=? AND status='researching'", (t["id"],))
            out = {"skipped": f"topic {t['id']}: {e}"[:400]}
            return {**out, "made": made} if made else out
        vids = res.get("videos") or []
        ok = db.q(f"SELECT id, kind FROM videos WHERE id IN ({','.join('?' * len(vids)) or 'NULL'}) AND stage!='failed'",
                  tuple(vids))
        if ok:
            made.append(res)
            if any(v["kind"] == "long" for v in ok):
                break  # the daily long video exists
            continue  # story was only good enough for a Short: keep looking for today's long video
        topic_row = db.one("SELECT status FROM topics WHERE id=?", (t["id"],))
        if vids and topic_row and topic_row["status"] not in ("held", "rejected"):
            break  # failed for a non-topic reason (quota/API): don't burn the next topics this run
    if made:
        return made[0] if len(made) == 1 else {"topics": [m.get("topic") for m in made],
                                               "videos": [v for m in made for v in m.get("videos", [])]}
    if not t:
        return {"skipped": "no selected topics — run research"}
    return {"skipped": "top topics failed fact-check", "last": res}


def publish_due():
    from workflows import pipeline
    return pipeline.publish_due(private_test=False)


def post_comments():
    """Post prepared comments on videos that have gone public."""
    from publishing import youtube
    done = []
    for v in db.q("SELECT id FROM videos WHERE stage='scheduled' AND publish_at <= strftime('%Y-%m-%dT%H:%M:%SZ','now')"):
        try:
            youtube.post_comment(v["id"])
            db.ex("UPDATE videos SET stage='published' WHERE id=?", (v["id"],))
            done.append(v["id"])
        except Exception as e:
            log.warning("comment for %s failed: %s", v["id"], e)
    return {"published": done}


def analytics():
    from analytics import collector
    out = {"public_stats": len(collector.public_stats())}   # API key: works without the analytics scope
    try:
        out["rows"] = collector.sync()
    except Exception as e:  # noqa: BLE001
        out["analytics_api"] = str(e)[:160]
    return out


def weekly_report():
    from analytics import collector
    return {"report": str(collector.weekly_report())}


def backup():
    dest = ROOT / "backups"
    dest.mkdir(exist_ok=True)
    out = dest / f"ssk_{datetime.now().strftime('%Y%m%d_%H%M')}.db"
    src = sqlite3.connect(db_path())
    dst = sqlite3.connect(out)
    src.backup(dst)
    dst.close()
    src.close()
    for old in sorted(dest.glob("ssk_*.db"))[:-14]:
        old.unlink()
    res = {"local": str(out)}
    folder = env("GDRIVE_BACKUP_FOLDER_ID")
    if folder:
        try:
            from googleapiclient.http import MediaFileUpload
            from publishing.youtube import service
            drive = service("drive", "v3")
            f = drive.files().create(body={"name": out.name, "parents": [folder]},
                                     media_body=MediaFileUpload(str(out)), fields="id").execute()
            res["drive_file_id"] = f["id"]
        except Exception as e:
            res["drive_error"] = str(e)[:200]
    return res


JOBS = {"research": research, "produce_next": produce_next, "publish_due": publish_due, "post_comments": post_comments,
        "analytics": analytics, "weekly_report": weekly_report, "backup": backup}


def run(name: str) -> dict:
    if name not in JOBS:
        return {"ok": False, "error": f"unknown job {name}"}
    if not LOCK.acquire(blocking=False):
        return {"ok": False, "error": "another job is running"}
    try:
        if name not in ("analytics", "weekly_report", "backup"):
            control.check(name)
        res = JOBS[name]()
        db.event("info", "jobs", f"{name} ok: {str(res)[:300]}")
        return {"ok": True, "result": res}
    except control.Stopped as e:
        return {"ok": False, "stopped": str(e)}
    except Exception as e:
        db.event("error", "jobs", f"{name} failed: {e}")
        log.error("job %s failed: %s", name, traceback.format_exc())
        return {"ok": False, "error": str(e)}
    finally:
        LOCK.release()
