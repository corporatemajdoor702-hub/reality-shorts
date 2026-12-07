import json
from agents import factcheck, social


def test_own_channel_video_is_a_primary_source():
    url = "https://www.youtube.com/watch?v=demo123"
    assert factcheck.trust_of(url) == "unknown"
    social.OWN.add(url)
    try:
        assert factcheck.trust_of(url) == "official"
    finally:
        social.OWN.discard(url)


def test_caption_text_from_json3(tmp_path):
    p = tmp_path / "v.hi.json3"
    p.write_text(json.dumps({"events": [{"segs": [{"utf8": "aaj hum "}, {"utf8": "naya ghar"}]}, {"tStartMs": 1},
                                        {"segs": [{"utf8": "dikhayenge\n"}]}]}), encoding="utf-8")
    assert social._json3_text(p) == "aaj hum naya ghar dikhayenge"


def test_offline_has_no_trends(monkeypatch):
    monkeypatch.setenv("SSK_OFFLINE", "1")
    assert social.trending() == [] and social.yt_source("https://www.youtube.com/watch?v=x") is None


def test_only_broadcaster_channels_count_as_aired_sources():
    for ok in ("Colors TV", "JioHotstar Reality", "SonyTV", "MTV India", "Shark Tank India"):
        assert social.BROADCASTERS.match(ok), ok
    for bad in ("Colors TV Fan Club", "Bollywood Bubble", "Bigg Boss Khabri", "Rohit Kalpanik"):
        assert not social.BROADCASTERS.match(bad), bad
