"""Fully automatic: find news -> script -> voice -> video -> YouTube upload."""
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import make_script
import make_video
import make_voice
import upload

QUERIES = ["Bigg Boss", "MTV Roadies"]
PROMPT = """Below are recent news headlines about Indian reality shows.
Pick ONE story and write a Hindi YouTube Short about it (simple spoken
Hindi, Devanagari, at most 90 words).
Rules: use ONLY facts stated in the headlines. Say "रिपोर्ट्स के मुताबिक"
for anything reported. No rumours, no insults, no claims about anyone's
private life or character, no opinions on real people. If headlines
disagree or are unclear, keep it general.
Format, with nothing else:
शीर्षक: (max 8 words)
[हुक] ...
[खबर] ...
[अंत] ... (ask viewers what they think)

HEADLINES:
"""


def fetch_xml(url, tries=3):
    """Download an RSS feed, waiting and retrying when the site says 'too many requests'."""
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                              "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return ET.fromstring(r.read())
        except Exception as error:
            print("Feed problem:", url[:70], error)
            time.sleep(10 * (attempt + 1))
    return None


def headlines():
    sources = []
    for q in QUERIES:
        quoted = urllib.parse.quote(q)
        sources.append("https://news.google.com/rss/search?hl=en-IN&gl=IN&ceid=IN:en&q="
                       + urllib.parse.quote(q + " when:2d"))
        sources.append(f"https://www.bing.com/news/search?q={quoted}&format=rss&cc=in")
    found = []
    for url in sources:
        root = fetch_xml(url)
        if root is None:
            continue
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            if title and title not in found:
                found.append(title)
    if not found:
        sys.exit("No news source answered. Try again later.")
    return found[:40]


def main():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        sys.exit("GEMINI_API_KEY is missing")
    seen = set()
    if os.path.exists("done.txt"):
        seen = {l.strip() for l in open("done.txt", encoding="utf-8")}
    fresh = [h for h in headlines() if h not in seen]
    if len(fresh) < 3:
        print("Not enough new headlines; skipping this run")
        return
    make_script.PROMPT = PROMPT
    script = make_script.write_script("\n".join(fresh[:15]), key)
    m = re.search(r"शीर्षक:\s*(.+)", script)
    title = re.sub(r"[{}\\<>]", " ", m.group(1)).strip() if m else "Reality show update"
    with open("script.txt", "w", encoding="utf-8") as f:
        f.write(script)
    make_voice.main()
    duration = float(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", "voice.wav"]))
    make_video.write_captions(make_voice.narration(script), duration)
    with open("captions.ass", "a", encoding="utf-8") as f:
        f.write(f"Dialogue: 1,{make_video.stamp(0)},{make_video.stamp(duration)},"
                f"Main,{{\\an8\\fs86\\c&H00FFFF&}}{title}\n")
    make_video.ffmpeg(
        "-f", "lavfi", "-i",
        f"gradients=s=1080x1920:c0=0x2b0a4f:c1=0x0a2a5e:speed=0.01:r=30:d={duration}",
        "-i", "voice.wav", "-vf", "ass=captions.ass", "-c:v", "libx264",
        "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-shortest", "video.mp4")
    with open("done.txt", "a", encoding="utf-8") as f:
        f.write("\n".join(fresh[:15]) + "\n")
    if os.environ.get("ELEVENLABS_FREE") == "1":
        title = title[:80] + " | elevenlabs.io"  # free plan asks for this credit
    os.environ["TOPIC"] = title
    upload.main()


if __name__ == "__main__":
    main()
