"""Automation dashboard (Flask). Local by default: http://127.0.0.1:8765  — basic auth from .env.
JSON API for n8n: POST /api/run/<job>   (same basic auth)."""
from __future__ import annotations
import hashlib
import hmac
import json
import threading
from functools import wraps
from flask import Flask, Response, abort, jsonify, redirect, render_template, request
from core import budget, control
from core.config import env
from database import db
from publishing import scheduler


def _auth_ok() -> bool:
    a = request.authorization
    user, pw = env("DASHBOARD_USER", "admin"), env("DASHBOARD_PASSWORD")
    if not pw or pw == "change-me":
        return request.remote_addr in ("127.0.0.1", "::1")  # no password set: local only
    return bool(a) and hmac.compare_digest(a.username or "", user) and hmac.compare_digest(a.password or "", pw)


def protected(f):
    @wraps(f)
    def w(*a, **k):
        if not _auth_ok():
            return Response("auth required", 401, {"WWW-Authenticate": 'Basic realm="SCENE KA SACH"'})
        return f(*a, **k)
    return w


def csrf_token() -> str:
    return hashlib.sha256((env("DASHBOARD_SECRET", "dev") + "csrf").encode()).hexdigest()[:32]


def state() -> dict:
    vids = db.q("""SELECT v.*, t.title, t.category FROM videos v JOIN topics t ON t.id=v.topic_id ORDER BY v.id DESC LIMIT 60""")
    for v in vids:
        v["publish_ist"] = scheduler.to_ist(v["publish_at"]) if v["publish_at"] else ""
        v["qc"] = json.loads(v["qc_json"] or "{}")
    return {
        "paused": control.paused(), "emergency": control.emergency(), "autonomous": control.autonomous_enabled(),
        "autonomous_runtime": control.get("autonomous_publishing", "0") == "1",
        "first_test_passed": control.get("first_test_passed") == "1",
        "topics": db.q("SELECT * FROM topics WHERE parent_topic_id IS NULL ORDER BY CASE status WHEN 'selected' THEN 0 "
                       "WHEN 'candidate' THEN 1 ELSE 2 END, score DESC, id DESC LIMIT 40"),
        "topic_counts": db.q("SELECT status, COUNT(*) n FROM topics GROUP BY status"),
        "videos": vids,
        "stage_counts": db.q("SELECT stage, COUNT(*) n FROM videos GROUP BY stage"),
        "upcoming": [v for v in vids if v["stage"] == "scheduled"],
        "published": db.q("SELECT v.youtube_id, v.kind, v.publish_at, t.title FROM videos v JOIN topics t ON t.id=v.topic_id "
                          "WHERE v.youtube_id IS NOT NULL ORDER BY v.id DESC LIMIT 30"),
        "budget": budget.report(),
        "monthly": db.q("SELECT substr(created_at,1,7) month, kind, COUNT(*) n, SUM(stage IN ('ready','scheduled','published','uploaded')) done "
                        "FROM videos GROUP BY month, kind ORDER BY month DESC LIMIT 12"),
        "perf": db.q("SELECT t.title, v.kind, v.youtube_id, SUM(a.views) views, AVG(a.avg_view_pct) pct, AVG(a.ctr) ctr, "
                     "SUM(a.subs_gained) subs FROM videos v JOIN topics t ON t.id=v.topic_id JOIN analytics a ON a.youtube_id=v.youtube_id "
                     "GROUP BY v.id ORDER BY views DESC LIMIT 15"),
        "events": db.q("SELECT * FROM events ORDER BY id DESC LIMIT 25"),
        "quota": db.q("SELECT * FROM quota ORDER BY day DESC LIMIT 3"),
    }


def create_app() -> Flask:
    app = Flask(__name__)
    db.init()

    @app.get("/")
    @protected
    def index():
        return render_template("index.html", s=state(), csrf=csrf_token())

    @app.get("/api/status")
    @protected
    def api_status():
        return jsonify(state())

    @app.post("/control/<action>")
    @protected
    def ctl(action):
        if request.form.get("csrf") != csrf_token():
            abort(403)
        if action == "pause":
            control.set("paused", "1")
        elif action == "resume":
            control.set("paused", "0")
        elif action == "stop":
            control.set("emergency_stop", "1")
            control.set("paused", "1")
        elif action == "clear-stop":
            if request.form.get("confirm") == "CLEAR":
                control.set("emergency_stop", "0")
        elif action == "first-test-passed":
            if request.form.get("confirm") == "REVIEWED":
                control.set("first_test_passed", "1")
        elif action == "autonomous-on":
            if control.get("first_test_passed") == "1" and request.form.get("confirm") == "PUBLISH":
                control.set("autonomous_publishing", "1")
        elif action == "autonomous-off":
            control.set("autonomous_publishing", "0")
        elif action.startswith("approve-"):
            control.set(f"approve:{int(action.split('-', 1)[1])}", "1")
        elif action.startswith("run-"):
            from workflows import jobs
            threading.Thread(target=jobs.run, args=(action[4:],), daemon=True).start()
        return redirect("/")

    @app.post("/api/run/<job>")
    @protected
    def api_run(job):
        from workflows import jobs
        if request.args.get("async") == "1":
            threading.Thread(target=jobs.run, args=(job,), daemon=True).start()
            return jsonify({"ok": True, "started": job})
        return jsonify(jobs.run(job))

    return app
