from pathlib import Path
from database import db
from production import excerpts
from production.visuals import record_asset


def test_only_the_subjects_own_channel_matches():
    assert excerpts.channel_matches("Rohit Kalpanik", "Rohit Kalpanik Vlogs")
    assert excerpts.channel_matches("Rohit Kalpanik", "RohitKalpanik")
    assert not excerpts.channel_matches("Rohit Kalpanik", "Rohit Sharma Fans")
    assert not excerpts.channel_matches("Rohit Kalpanik", "Bollywood Bubble")
    assert not excerpts.channel_matches("Rohit Kalpanik", "Rohit Kalpanik - JioHotstar")   # OTT/studio names blocked
    assert not excerpts.channel_matches("", "Anything")
    assert excerpts.channel_matches("Rohit Kalpanik (Kalpanik Foods / Demo Show)", "Rohit Kalpanik")
    assert excerpts.channel_matches("Rohit Kalpanik (Kalpanik Foods)", "Kalpanik Foods")
    assert not excerpts.channel_matches("Rohit Kalpanik (Demo Show India)", "Demo Show India News")
    assert not excerpts.channel_matches("Rohit Kalpanik (Shark Tank India)", "Shark Tank India")   # broadcaster's show
    assert not excerpts.channel_matches("Rohit Kalpanik", "Rohit Kalpanik Films")                   # film company
    assert not excerpts.channel_matches("Rohit Kalpanik", "Rohit Kalpanik Music")


def test_moments_skip_intro_and_outro():
    m = excerpts.moments(600, 3, 6)
    assert m[0] >= 90 and m[-1] <= 510 - 6 + 0.1 and m == sorted(m)


def test_offline_means_no_excerpts(monkeypatch):
    monkeypatch.setenv("SSK_OFFLINE", "1")
    assert excerpts.plan([{"n": 1}, {"n": 2}], [5, 5], "Rohit Kalpanik", "", Path("."), None) == {}


def test_excerpt_assets_pass_the_licence_check_only_while_enabled(monkeypatch, tmp_path):
    monkeypatch.delenv("SSK_OFFLINE", raising=False)
    monkeypatch.setattr(excerpts, "cfg", lambda: {"enabled": True})
    record_asset(None, tmp_path / "a.mp4", "video", "youtube_excerpt", "fair-dealing excerpt (commentary)")
    db.ex("INSERT INTO control(key,value) VALUES('excerpts_paused','1') ON CONFLICT(key) DO UPDATE SET value='1'")
    record_asset(None, tmp_path / "b.mp4", "video", "youtube_excerpt", "fair-dealing excerpt (commentary)")
    ok = {Path(r["path"]).name: r["usage_ok"] for r in db.q("SELECT path, usage_ok FROM assets")}
    assert ok == {"a.mp4": 1, "b.mp4": 0}


def test_budget_keeps_excerpts_under_a_quarter(monkeypatch, tmp_path):
    monkeypatch.delenv("SSK_OFFLINE", raising=False)
    monkeypatch.setattr(excerpts, "cfg", lambda: {"enabled": True, "max_share": 0.25, "min_seconds": 3, "max_seconds": 6})
    monkeypatch.setattr(excerpts, "find_source", lambda s, t: {"id": "x", "url": "u", "title": "t", "channel": "Rohit Kalpanik Vlogs", "duration": 600.0})
    cuts = []
    def fake_cut(src, st, sec, out):
        p = Path(str(out) + ".mp4"); p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"0" * 30000)
        cuts.append(sec); return p
    monkeypatch.setattr(excerpts, "cut", fake_cut)
    scenes = [{"n": i, "visual": {"type": "photo"}} for i in range(20)]
    slots = [5.0] * 20
    out = excerpts.plan(scenes, slots, "Rohit Kalpanik", "", tmp_path, None)
    assert out and 0 not in out
    assert sum(v["seconds"] for v in out.values()) <= 0.25 * sum(slots)
    assert all(3 <= v["seconds"] <= 6 for v in out.values())
    assert all(v["credit"] == "Clip: Rohit Kalpanik Vlogs / YouTube" for v in out.values())


def test_long_scene_is_filled_with_several_cuts_and_clip_scenes_come_first(monkeypatch, tmp_path):
    monkeypatch.setattr(excerpts, "enabled", lambda: True)
    monkeypatch.setattr(excerpts, "cfg", lambda: {"max_share": 0.25, "min_seconds": 3, "max_seconds": 6})
    monkeypatch.setattr(excerpts, "find_source", lambda s, t: {"id": "x", "url": "u", "title": "t", "channel": "Rohit Kalpanik Vlogs", "duration": 900.0})
    def fake_cut(src, st, sec, out):
        p = Path(str(out) + ".mp4"); p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"0" * 30000); return p
    monkeypatch.setattr(excerpts, "cut", fake_cut)
    scenes = [{"n": i, "visual": {"type": "clip" if i == 7 else "stat_card"}} for i in range(10)]
    out = excerpts.plan(scenes, [16.0] * 10, "Rohit Kalpanik", "", tmp_path, None)
    assert list(out) == [7]
    assert len(out[7]["parts"]) == 3 and abs(out[7]["seconds"] - 16.0) < 1e-6


def test_show_clips_need_the_switch(monkeypatch):
    monkeypatch.setattr(excerpts, "cfg", lambda: {"show_clips": False})
    assert excerpts.find_show_source("Rohit Kalpanik") is None
