"""End-to-end: research -> dossier -> long + 2 shorts -> render -> QC -> SEO -> thumbnails -> gate -> (fake) upload.
Uses mock LLM fixtures (fictional demo story) and the espeak test voice. Slow (~minutes): run with -m e2e."""
import json
from pathlib import Path
import pytest
from core import control
from database import db

pytestmark = pytest.mark.e2e


class FakeReq:
    def __init__(self, result):
        self.result = result

    def execute(self):
        return self.result

    def next_chunk(self):
        return None, self.result


class FakeYT:
    """Minimal stand-in for the YouTube API client, recording calls."""
    def __init__(self):
        self.calls = []
        self.n = 0

    def __getattr__(self, name):
        yt = self

        class R:
            def __getattr__(self, method):
                def f(**kw):
                    yt.calls.append(f"{name}.{method}")
                    if (name, method) == ("videos", "insert"):
                        yt.n += 1
                        yt.last_body = kw["body"]
                        return FakeReq({"id": f"FAKEID{yt.n}"})
                    if (name, method) == ("videos", "list"):
                        return FakeReq({"items": [{"snippet": {"title": yt.last_body["snippet"]["title"]},
                                                   "status": {"uploadStatus": "uploaded", "publishAt": yt.last_body["status"].get("publishAt")}}]})
                    if (name, method) == ("playlists", "list"):
                        return FakeReq({"items": []})
                    if (name, method) == ("playlists", "insert"):
                        return FakeReq({"id": "PL123"})
                    return FakeReq({"id": "ok"})
                return f
        return lambda: R()


def _fake_excerpts(monkeypatch):
    """Exercise the excerpt path (frame + clip audio in the mix) with a generated clip instead of YouTube."""
    import subprocess
    from production import excerpts
    monkeypatch.setattr(excerpts, "enabled", lambda: True)
    monkeypatch.setattr(excerpts, "find_source", lambda s, t="": {"id": "demo", "url": "https://www.youtube.com/watch?v=demo",
                                                                   "title": "demo vlog", "channel": "Rohit Kalpanik Vlogs",
                                                                   "duration": 600.0})

    def cut(src, st, sec, out):
        out.parent.mkdir(parents=True, exist_ok=True)
        p = out.with_suffix(".mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=size=1280x720:rate=30:d={sec}",
                        "-f", "lavfi", "-i", f"sine=frequency=440:d={sec}", "-shortest", "-c:v", "libx264", "-preset",
                        "ultrafast", "-c:a", "aac", str(p)], check=True)
        return p
    monkeypatch.setattr(excerpts, "cut", cut)


def test_full_pipeline(monkeypatch, tmp_path):
    from workflows import pipeline
    from publishing import gate, youtube
    _fake_excerpts(monkeypatch)
    from core.config import settings
    monkeypatch.setitem(settings()["research"], "mode", "grounded")   # offline fixtures cover the grounded path
    res = pipeline.research_cycle()
    assert res["candidates"] == 2 and len(res["selected"]) == 1          # low-score demo topic not selected
    tid = res["selected"][0]
    out = pipeline.produce_topic(tid)
    assert len(out["videos"]) == 3, out
    vids = db.q("SELECT * FROM videos ORDER BY id")
    for v in vids:
        # demo content is correctly HELD from public: only for being test content
        assert v["stage"] == "held", (v["id"], v["stage"], v["hold_reason"])
        reasons = [r.strip() for r in v["hold_reason"].split(";")]
        assert all(r.startswith(("autonomous publishing not enabled", "test voice used", "built with mock")) for r in reasons), reasons
        qc = json.loads(v["qc_json"])
        assert qc["ok"], qc
        assert Path(v["thumbnail_path"]).exists()
        meta = json.loads(Path(v["metadata_path"]).read_text())
        assert meta["sources"] and "Disclosure" in meta["description"]
        assert len(json.loads((Path(v["thumbnail_path"]).parent / "thumbnails.json").read_text())["concepts"]) == 3
    ex = db.q("SELECT video_id, usage_ok, attribution FROM assets WHERE origin='youtube_excerpt'")
    assert {e["video_id"] for e in ex} == {v["id"] for v in vids} and all(e["usage_ok"] == 1 for e in ex)
    assert "Clip: Rohit Kalpanik Vlogs / YouTube" in json.loads(Path(vids[0]["metadata_path"]).read_text())["description"]
    long_v = vids[0]
    assert long_v["kind"] == "long" and long_v["duration_s"] >= 8 * 60
    meta = json.loads(Path(long_v["metadata_path"]).read_text())
    assert len(meta["chapters"]) >= 5 and meta["chapters"][0]["t"] == 0.0
    assert all(v["kind"] == "short" and v["duration_s"] <= 60 for v in vids[1:])

    # public gate must HOLD demo content (mock LLM + test voice + autonomous off)
    g = gate.evaluate(long_v["id"], "public")
    assert not g["ok"] and any("test voice" in r for r in g["reasons"]) and any("mock" in r for r in g["reasons"])
    # private test upload is allowed: exercise upload path with a fake API client
    fake = FakeYT()
    monkeypatch.setattr(youtube, "service", lambda *a, **k: fake)
    r = pipeline.publish_due(private_test=True)
    assert [x.get("youtube_id") for x in r] == ["FAKEID1", "FAKEID2", "FAKEID3"]
    assert fake.last_body["status"]["privacyStatus"] == "private"
    assert fake.last_body["status"]["containsSyntheticMedia"] is True
    assert "thumbnails.set" in fake.calls and "playlistItems.insert" in fake.calls
    assert "captions.insert" not in fake.calls   # off by default (burned-in subs; saves 400 quota units per video)
    # duplicate prevention: second run uploads nothing
    assert pipeline.publish_due(private_test=True) == []
    assert youtube.upload(long_v["id"]) == "FAKEID1"
    assert youtube.quota_used() >= 3 * 1600
    # emergency stop halts publishing
    control.set("emergency_stop", "1")
    with pytest.raises(control.Stopped):
        pipeline.publish_due()
