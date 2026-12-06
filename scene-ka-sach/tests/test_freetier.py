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
