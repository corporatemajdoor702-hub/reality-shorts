import shutil
import subprocess
import pytest
from agents import news
from voiceovers import tts


def test_quote_verification():
    art = "Salman Khan returned as host of the show on Sunday, according to the channel's official statement released in Mumbai."
    assert news.quote_in("returned as host of the show on Sunday, according to the channel's official statement", art)
    assert not news.quote_in("returned as host of the show on Monday, according to the channel's official statement", art)
    assert not news.quote_in("too short", art)


def test_bing_link_unwrapped(monkeypatch):
    xml = b"""<rss><channel><item><title>Big news - Example Daily</title>
    <link>https://www.bing.com/news/apiclick.aspx?ref=FexRss&amp;url=https%3a%2f%2fwww.ndtv.com%2fstory-1&amp;c=1</link>
    <pubDate>Sat, 06 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>"""

    class R:
        ok = True
        content = xml
    monkeypatch.setattr(news, "request", lambda *a, **k: R())
    items = news._feed("https://www.bing.com/news/search?q=x&format=rss")
    assert items[0]["url"] == "https://www.ndtv.com/story-1"
    assert items[0]["title"] == "Big news" and items[0]["publisher"] == "Example Daily"


@pytest.mark.skipif(not shutil.which("espeak-ng"), reason="needs espeak-ng")
def test_split_points_near_real_pauses(tmp_path):
    texts = ["Pehla scene chhota sa hai.", "Doosra scene thoda lamba hai aur isme zyada shabd hain, taaki timing badle.",
             "Teesra scene khatam."]
    wav = tmp_path / "g.wav"
    subprocess.run(["espeak-ng", "-v", "en-029", "-s", "150", "-g", "40", "-w", str(wav), " ".join(texts)], check=True)
    dur = tts.ffprobe_duration(wav)
    cuts = tts.split_points(texts, dur, tts.silences(wav))
    assert len(cuts) == 2 and 0 < cuts[0] < cuts[1] < dur
    total = sum(map(len, texts))
    for c, frac in zip(cuts, (len(texts[0]) / total, (len(texts[0]) + len(texts[1])) / total)):
        assert abs(c - dur * frac) < 2.5


def test_pixabay_video_picks_matching_orientation(monkeypatch, tmp_path):
    from production import visuals

    class R:
        ok = True
        def __init__(self, j=None, content=b""):
            self._j, self.content = j, content
        def json(self):
            return self._j

    hits = {"hits": [
        {"id": 1, "duration": 10, "user": "a", "pageURL": "u1", "videos": {"large": {"url": "L1", "width": 1920, "height": 1080}}},
        {"id": 2, "duration": 10, "user": "b", "pageURL": "u2", "videos": {"large": {"url": "L2", "width": 1080, "height": 1920}}}]}
    monkeypatch.setenv("PIXABAY_API_KEY", "k")
    monkeypatch.delenv("SSK_OFFLINE", raising=False)
    monkeypatch.setattr(visuals, "LIB", tmp_path)
    monkeypatch.setattr(visuals, "request", lambda m, url, **k: R(hits) if "api" in url else R(content=b"x" * 60000))
    got = visuals.pixabay_video("cinema audience", "portrait")
    assert got["author"] == "b" and got["license"] == "Pixabay Content License" and got["video"]
    assert visuals.OK_LICENSES.match(got["license"])
