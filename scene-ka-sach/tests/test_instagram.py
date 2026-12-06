"""Instagram Reels cross-posting — queue + timed publish, with fake gh/openssl/HTTP (no network)."""
import json
import shutil
from pathlib import Path
from database import db
from publishing import instagram


def _video(tmp_path, kind="short"):
    mp4 = tmp_path / "v.mp4"; mp4.write_bytes(b"\0" * 1000)
    meta = tmp_path / "m.json"
    meta.write_text(json.dumps({"recommended_title": "Title", "description": "Hook line\n\nBody\n\n📚 Sources / Receipts\n• x",
                                "hashtags": ["#Shorts", "#BiggBoss", "#Salman"]}), encoding="utf-8")
    db.ex("INSERT INTO topics(title,normalized) VALUES('t','t')")
    return db.ex("INSERT INTO videos(topic_id,kind,video_path,metadata_path,youtube_id) VALUES(1,?,?,?,'yt1')",
                  (kind, str(mp4), str(meta)))


def _fakes(monkeypatch, tmp_path, calls):
    store = tmp_path / "release"; store.mkdir()
    monkeypatch.setenv("IG_ACCESS_TOKEN", "tok"); monkeypatch.setenv("IG_USER_ID", "17841")
    monkeypatch.setenv("SSK_QUEUE_KEY", "k")

    def gh(*a, check=True):
        calls.append(("gh",) + a)
        if a[:2] == ("release", "upload"):
            shutil.copy(a[3], store)
        if a[:2] == ("release", "download"):
            shutil.copy(store / a[4], Path(a[6]) / a[4])
        return type("P", (), {"returncode": 0})()
    monkeypatch.setattr(instagram, "_gh", gh)
    monkeypatch.setattr(instagram, "_openssl", lambda args, s, d: shutil.copy(s, d))

    class R:
        ok = True; status_code = 200; text = ""
        def __init__(self, j): self._j = j
        def json(self): return self._j

    def req(method, url, **k):
        calls.append((method, url))
        if url.endswith("/media"):
            return R({"id": "C1", "uri": "https://rupload.facebook.com/ig-api-upload/v23.0/C1"})
        if "rupload" in url:
            assert k["headers"]["file_size"] == "1000"
            return R({"success": True})
        if url.endswith("/C1"):
            return R({"status_code": "FINISHED"})
        if url.endswith("/media_publish"):
            return R({"id": "IGMEDIA9"})
        raise AssertionError(url)
    monkeypatch.setattr(instagram, "request", req)


def test_caption_limits_and_disclosure():
    c = instagram.caption({"recommended_title": "T", "description": "Hook\n\n📚 Sources\n• a",
                           "hashtags": ["#Shorts"] + [f"#t{i}" for i in range(40)]})
    assert "#Shorts" not in c and len(c) <= 2200 and "AI voice" in c
    assert len([w for w in c.split() if w.startswith("#")]) <= 30


def test_queue_then_post_at_slot(monkeypatch, tmp_path):
    calls = []
    _fakes(monkeypatch, tmp_path, calls)
    vid = _video(tmp_path)
    assert instagram.queue(vid, "2020-01-01T03:30:00Z")["queued"] == vid
    assert instagram.queue(vid, "2020-01-01T03:30:00Z")["skipped"] == "already queued"
    monkeypatch.setattr(instagram, "_utc", lambda iso: __import__("datetime").datetime.now(__import__("datetime").timezone.utc))
    res = instagram.post_due()
    assert res == [{"video": vid, "instagram_media_id": "IGMEDIA9"}]
    row = db.one("SELECT * FROM ig_queue WHERE video_id=?", (vid,))
    assert row["status"] == "posted" and row["ig_media_id"] == "IGMEDIA9"
    assert any(c[:3] == ("gh", "release", "delete-asset") for c in calls)


def test_not_due_yet_is_left_alone(monkeypatch, tmp_path):
    calls = []
    _fakes(monkeypatch, tmp_path, calls)
    vid = _video(tmp_path)
    instagram.queue(vid, "2099-01-01T03:30:00Z")
    assert instagram.post_due() == []
    assert db.one("SELECT status FROM ig_queue WHERE video_id=?", (vid,))["status"] == "queued"


def test_long_videos_not_queued(monkeypatch, tmp_path):
    _fakes(monkeypatch, tmp_path, [])
    assert "skipped" in instagram.queue(_video(tmp_path, "long"), "2099-01-01T03:30:00Z")


def test_facebook_style_token_finds_linked_ig_account(monkeypatch):
    monkeypatch.setenv("IG_ACCESS_TOKEN", "EAAxyz")
    seen = []

    class R:
        ok = True
        def json(self):
            return {"data": [{"name": "Page", "instagram_business_account": {"id": "178", "username": "scenekasach"}}]}
    monkeypatch.setattr(instagram, "request", lambda m, url, **k: (seen.append(url), R())[1])
    assert instagram.account()["user_id"] == "178"
    assert seen[0].startswith("https://graph.facebook.com/") and seen[0].endswith("/me/accounts")


def test_caption_credits_clips():
    from publishing import instagram
    meta = {"recommended_title": "T", "hashtags": ["#Shorts", "#Bollywood"],
            "description": "hook\n\n📚 Sources\n• x\n\n🎞️ Clip & image credits\n• Clip: Rohit Kalpanik Vlogs / YouTube — demo https://y"}
    c = instagram.caption(meta)
    assert "🎞️ Clip: Rohit Kalpanik Vlogs / YouTube" in c and "#Shorts" not in c
