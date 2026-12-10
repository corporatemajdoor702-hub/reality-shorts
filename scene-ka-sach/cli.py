#!/usr/bin/env python3
"""SCENE KA SACH command line.  python cli.py --help"""
from __future__ import annotations
import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from database import db  # noqa: E402

db.init()


def main():
    ap = argparse.ArgumentParser(prog="ssk")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("stats")
    sub.add_parser("brand", help="generate logo, banner, profile image, intro/outro")
    sub.add_parser("research", help="run one research cycle (20 topics) and select the best")
    p = sub.add_parser("produce", help="produce a topic package (long + shorts)")
    p.add_argument("--topic", type=int)
    p = sub.add_parser("publish", help="schedule ready videos (gate enforced)")
    p.add_argument("--private-test", action="store_true", help="upload as PRIVATE for review (no schedule)")
    sub.add_parser("analytics")
    sub.add_parser("report")
    sub.add_parser("backup")
    sub.add_parser("budget")
    sub.add_parser("youtube-auth", help="authorise the channel (opens browser)")
    sub.add_parser("check-handles")
    sub.add_parser("check-setup", help="verify keys + connectivity for each integration")
    sub.add_parser("instagram-post", help="post queued Reels whose slot is due (runs at 08:55 / 17:55 IST)")
    ex = sub.add_parser("excerpt-test", help="find a subject's own YouTube upload and cut one framed test clip")
    ex.add_argument("--subject", required=True)
    ex.add_argument("--aired", default="", help="also test reading official show uploads about this person")
    dg = sub.add_parser("diag-refusal", help="find which prompt part makes the model refuse a topic")
    dg.add_argument("--topic", type=int)
    p = sub.add_parser("control")
    p.add_argument("action", choices=["pause", "resume", "stop", "clear-stop", "enable-autonomous", "disable-autonomous",
                                       "pause-excerpts", "resume-excerpts"])
    p = sub.add_parser("approve", help="human approval for a held video")
    p.add_argument("video_id", type=int)
    p = sub.add_parser("dashboard")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    sub.add_parser("daemon", help="built-in scheduler (alternative to n8n)")
    p = sub.add_parser("autopilot", help="one unattended cycle (GitHub Actions)")
    p.add_argument("--prefer", choices=["long", "short", "publish"], default="long")
    a = ap.parse_args()

    from core import budget, control
    if a.cmd == "status":
        print(json.dumps({"paused": control.paused(), "emergency_stop": control.emergency(),
                          "autonomous": control.autonomous_enabled(),
                          "topics": db.q("SELECT status, COUNT(*) n FROM topics GROUP BY status"),
                          "videos": db.q("SELECT stage, kind, COUNT(*) n FROM videos GROUP BY stage, kind"),
                          "budget": budget.report()}, indent=1, ensure_ascii=False))
    elif a.cmd == "stats":
        from analytics import collector
        rows = collector.public_stats()
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        lines = [f"| {r['video']} | {r['kind']} | {(r['publish_at'] or '')[:16]} | {r['views'] if r['visible'] else 'not public'} "
                 f"| {r['likes']} | {r['comments']} | {r['title'][:60]} |" for r in rows]
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as f:
                f.write("## Video stats\n| id | kind | publish (UTC) | views | likes | comments | title |\n|---|---|---|---|---|---|---|\n"
                        + "\n".join(lines) + "\n")
    elif a.cmd == "brand":
        from production.brand_assets import build_all
        print(build_all())
    elif a.cmd in ("research", "analytics", "backup"):
        from workflows import jobs
        print(json.dumps(jobs.run(a.cmd), indent=1, ensure_ascii=False, default=str))
    elif a.cmd == "produce":
        from workflows import jobs, pipeline
        res = pipeline.produce_topic(a.topic) if a.topic else jobs.run("produce_next")
        print(json.dumps(res, indent=1, ensure_ascii=False, default=str))
    elif a.cmd == "publish":
        from workflows import pipeline
        print(json.dumps(pipeline.publish_due(private_test=a.private_test), indent=1, ensure_ascii=False))
    elif a.cmd == "report":
        from workflows import jobs
        print(jobs.run("weekly_report"))
    elif a.cmd == "budget":
        print(json.dumps(budget.report(), indent=1))
    elif a.cmd == "youtube-auth":
        from publishing import youtube
        youtube.credentials(interactive=True)
        ch = youtube.channel_info()
        print("Authorised channel:", ch.get("snippet", {}).get("title"), ch.get("id"))
    elif a.cmd == "check-handles":
        from core.config import settings
        from publishing.youtube import handle_available
        for h in settings()["brand"]["handle_candidates"]:
            r = handle_available(h)
            print(f"{h}: {'AVAILABLE (no channel found)' if r else 'TAKEN' if r is False else 'cannot check (set YOUTUBE_API_KEY)'}")
    elif a.cmd == "excerpt-test":
        from production import excerpts, renderer
        from agents import social
        tr = social.trending()
        print(f"trending items: {len(tr)}", *[t["title"][:110] for t in tr[:12]], sep="\n  ")
        own = social.own_videos(a.subject, limit=1)
        print("own-video source:", [(o["publisher"], o["url"], len(o["text"])) for o in own],
              (own[0]["text"][:400] if own else ""))
        from agents import news
        from core.config import settings as _s
        for fu in _s()["research"].get("publisher_feeds", []):
            print(f"  feed {len(news._feed(fu)):3d} items  {fu}")
        hits = news.search(f"{a.aired or a.subject} bigg boss", days=60, limit=25)
        readable = [h for h in hits if len(news.article_text(h["url"])) >= 600]
        print(f"news search: {len(hits)} results, {len(readable)} readable:",
              [h["publisher"] or h["url"][:40] for h in readable][:12])
        if a.aired:
            sv = social.show_videos(a.aired, limit=2)
            print("aired sources:", [(o["publisher"], o["title"][:70], len(o["text"])) for o in sv])
            print("show clip source:", excerpts.find_show_source(a.aired))
        src = excerpts.find_source(a.subject)
        print("source:", src)
        if not src:
            sys.exit(1)
        from core.config import data
        out = data("output") / "excerpt_test"
        clip = excerpts.cut(src, excerpts.moments(src["duration"], 1, 6)[0], 5, out / "ex_test")
        print("clip:", clip)
        if not clip:
            sys.exit(1)
        for W, H in ((1080, 1920), (1920, 1080)):
            print("framed:", renderer.frame_excerpt([(clip, 4.5)], f"Clip: {src['channel']} / YouTube", W, H, 30, 6.0,
                                                    out / f"framed_{W}x{H}.mp4"))
    elif a.cmd == "diag-refusal":
        from workflows import diag_refusal
        diag_refusal.run(a.topic)
    elif a.cmd == "instagram-post":
        from publishing import instagram
        res = instagram.post_due()
        print(json.dumps(res, indent=1, ensure_ascii=False))
        if any("error" in r for r in res):
            sys.exit(1)
    elif a.cmd == "check-setup":
        from workflows.setup_check import run
        run()
    elif a.cmd == "control":
        m = {"pause": ("paused", "1"), "resume": ("paused", "0"), "stop": ("emergency_stop", "1"),
             "clear-stop": ("emergency_stop", "0"), "disable-autonomous": ("autonomous_publishing", "0"),
             "pause-excerpts": ("excerpts_paused", "1"), "resume-excerpts": ("excerpts_paused", "0")}
        if a.action == "enable-autonomous":
            if control.get("first_test_passed") != "1":
                sys.exit("Refused: the first private production test has not been marked as passed "
                         "(dashboard → 'Mark first test passed' after you review the private upload).")
            control.set("autonomous_publishing", "1")
            print("Runtime switch ON. Also set publishing.autonomous: true in config/settings.yaml.")
        else:
            control.set(*m[a.action])
            print("ok", a.action)
    elif a.cmd == "approve":
        control.set(f"approve:{a.video_id}", "1")
        print("approved video", a.video_id)
    elif a.cmd == "dashboard":
        from dashboard.app import create_app
        create_app().run(host=a.host, port=a.port)
    elif a.cmd == "daemon":
        daemon()
    elif a.cmd == "autopilot":
        sys.exit(autopilot(a.prefer))


def autopilot(prefer: str) -> int:
    """research (if needed) -> produce -> upload everything produced this run.
    Autonomous (SSK_AUTONOMOUS=1): scheduled public releases via publishAt, gate enforced.
    Otherwise: PRIVATE uploads for review. Video files are not kept between CI runs, so all uploads happen now."""
    import os
    from core import control
    from workflows import jobs, pipeline
    report = {"autonomous": control.autonomous_enabled()}
    started = db.one("SELECT datetime('now') t")["t"]
    if control.emergency() or control.paused():
        report["stopped"] = "paused/emergency stop"
    else:
        if not control.get("social_first_v1"):  # once: owner wants trending social topics, not the old news queue
            db.ex("UPDATE topics SET status='candidate' WHERE status IN ('selected','researched') AND parent_topic_id IS NULL")
            control.set("social_first_v1", "done")
        if not control.get("niche_reset_v1"):  # once: 7 Dec trend research picked sports/politics/regional topics
            db.ex("UPDATE topics SET status='skipped' WHERE status IN ('candidate','selected') AND parent_topic_id IS NULL "
                  "AND created_at >= '2026-12-07'")
            control.set("niche_reset_v1", "done")
        if prefer == "long":
            for name in ("analytics", "weekly_report"):
                report[name] = jobs.run(name)
            from agents import tips
            if tips.open_tips() or not db.one("SELECT id FROM topics WHERE status='selected' AND parent_topic_id IS NULL"):
                report["research"] = jobs.run("research")   # owner tips are always researched straight away
        from workflows import carry
        try:
            report["restored"] = carry.restore()   # videos finished earlier but not yet uploaded (quota/outage)
        except Exception as e:  # noqa: BLE001
            report["restored"] = {"error": str(e)[:200]}
        if prefer != "publish":   # 'publish' = upload-only run right after the YouTube quota resets (13:30 IST)
            report["produce"] = jobs.produce_next(prefer)
        try:
            report["publish"] = pipeline.publish_due(private_test=not report["autonomous"])
        except Exception as e:  # noqa: BLE001
            report["publish_error"] = str(e)
        report["comments"] = jobs.run("post_comments")
        try:
            report["parked_for_next_run"] = carry.park()
        except Exception as e:  # noqa: BLE001
            report["parked_for_next_run"] = {"error": str(e)[:200]}
        try:
            from production import excerpts
            report["copyright_check"] = excerpts.check_strikes()
        except Exception as e:  # noqa: BLE001
            report["copyright_check"] = {"unknown": str(e)[:160]}
    text = json.dumps(report, indent=1, ensure_ascii=False, default=str)
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("## SCENE KA SACH autopilot\n```json\n" + text[:60000] + "\n```\n")
    failed = db.q("SELECT id, hold_reason FROM videos WHERE stage='failed' AND created_at >= ?", (started,))
    # out of daily upload quota is expected (parked, uploaded by the 13:42 IST run): not a failure
    pub_errors = [p for p in report.get("publish") or [] if isinstance(p, dict) and "error" in p
                  and "units; used" not in str(p["error"])]
    errors = [k for k in ("research",) if isinstance(report.get(k), dict) and report[k].get("ok") is False]
    nothing = isinstance(report.get("produce"), dict) and "skipped" in report["produce"] and prefer == "long"
    if errors or nothing or failed or pub_errors or "publish_error" in report:
        print(f"::error::autopilot problems: errors={errors} nothing_produced={nothing} failed_videos={len(failed)} "
              f"publish_errors={len(pub_errors)}")
        return 1
    return 0


def daemon():
    """Minimal scheduler if you don't run n8n. Times in IST."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from workflows import jobs
    plan = {"06:10": "analytics", "07:00": "research", "09:00": "produce_next", "14:00": "produce_next",
            "23:30": "backup"}
    last = {}
    print("daemon running (Ctrl+C to stop):", plan, "+ publish_due hourly")
    while True:
        now = datetime.now(ZoneInfo("Asia/Kolkata"))
        hm = now.strftime("%H:%M")
        key = now.strftime("%Y-%m-%d ") + hm
        if hm in plan and last.get(hm) != key:
            last[hm] = key
            print(now, plan[hm], jobs.run(plan[hm]))
        if now.minute == 5 and last.get("hourly") != now.strftime("%Y-%m-%d %H"):
            last["hourly"] = now.strftime("%Y-%m-%d %H")
            print(now, "publish_due", jobs.run("publish_due"), jobs.run("post_comments"))
        if now.weekday() == 0 and hm == "08:00" and last.get("weekly") != key:
            last["weekly"] = key
            print(now, jobs.run("weekly_report"))
        time.sleep(20)


if __name__ == "__main__":
    main()
