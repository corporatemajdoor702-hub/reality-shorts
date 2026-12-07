import json
import subprocess
from agents import social, tips


def test_only_owner_issues_titled_tip_are_read(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY_OWNER", "owner")
    monkeypatch.setenv("GH_TOKEN", "x")
    monkeypatch.delenv("SSK_OFFLINE", raising=False)
    seen = {}

    def fake_gh(*args):
        seen["args"] = args
        out = [{"number": 1, "title": "Tip", "body": "https://www.instagram.com/reel/abc"},
               {"number": 2, "title": "Bug in video", "body": "..."}]
        return subprocess.CompletedProcess(args, 0, json.dumps(out), "")
    monkeypatch.setattr(tips, "_gh", fake_gh)
    got = tips.open_tips()
    assert [i["number"] for i in got] == [1]
    assert "--author" in seen["args"] and "owner" in seen["args"]


def test_tip_links_become_research_items(monkeypatch):
    def fake_source(url, captions=True):
        if "unreadable" in url:
            return None
        return {"url": url, "title": "Rohit Kalpanik ka naya reel", "description": "", "channel": "rohitkalpanik",
                "date": "2026-12-06", "platform": "Instagram"}
    monkeypatch.setattr(social, "yt_source", fake_source)
    items = tips.signals([{"number": 7, "title": "tip", "body": "dekho ye trending hai https://www.instagram.com/reel/abc\n"
                                                                 "https://x.example.org/unreadable"}])
    assert [i["tip_issue"] for i in items] == [7, 7]
    assert items[0]["title"].startswith("[OWNER TIP #7] Rohit Kalpanik ka naya reel") and "dekho ye trending hai" in items[0]["title"]
    assert items[0]["publisher"] == "Instagram: rohitkalpanik"
    assert "link not readable" in items[1]["title"]
