"""Make a vertical video from voice.wav, script.txt and Wikimedia Commons photos."""
import html
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request

from make_voice import narration

AGENT = {"User-Agent": "history-shorts/0.1 (https://github.com/%s)"
         % os.environ.get("GITHUB_REPOSITORY", "personal/project")}
OPEN_LICENSE = re.compile(r"^(CC0|Public domain|CC BY(-SA)? )", re.I)


def fetch(url):
    request = urllib.request.Request(url, headers=AGENT)
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def clean(value):
    return html.unescape(re.sub(r"<[^>]+>", "", value)).strip()


def get_photos(topic, wanted=6):
    query = urllib.parse.urlencode({
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": topic + " filetype:bitmap", "gsrnamespace": 6,
        "gsrlimit": 30, "prop": "imageinfo",
        "iiprop": "url|mime|extmetadata", "iiurlwidth": 1920,
    })
    data = json.loads(fetch("https://commons.wikimedia.org/w/api.php?" + query))
    pages = sorted(data.get("query", {}).get("pages", {}).values(),
                   key=lambda p: p.get("index", 0))
    files, credits = [], []
    for page in pages:
        info = page["imageinfo"][0]
        meta = info.get("extmetadata", {})
        licence = meta.get("LicenseShortName", {}).get("value", "")
        if info.get("mime") != "image/jpeg" or not OPEN_LICENSE.match(licence):
            continue
        name = f"photo{len(files)}.jpg"
        try:
            with open(name, "wb") as f:
                f.write(fetch(info.get("thumburl") or info["url"]))
        except OSError as error:
            print("Skipped a photo:", error)
            continue
        author = clean(meta.get("Artist", {}).get("value", "Unknown"))
        files.append(name)
        credits.append(f"{page['title']} | {author} | {licence} | {info['descriptionurl']}")
        if len(files) == wanted:
            break
    if not files:
        sys.exit("No openly licensed photos found for: " + topic)
    return files, credits


def stamp(seconds):
    cs = int(round(seconds * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"


def write_captions(text, duration):
    chunks = []
    for sentence in re.split(r"(?<=[।?!.])\s+|\n", text):
        words = sentence.split()
        chunks += [" ".join(words[i:i + 5]) for i in range(0, len(words), 5)]
    total = sum(len(c) for c in chunks)
    head = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,Noto Sans Devanagari,72,&H00FFFFFF,&H00000000,&H80000000,1,1,5,2,2,80,80,420,1

[Events]
Format: Layer, Start, End, Style, Text
"""
    start = 0.0
    with open("captions.ass", "w", encoding="utf-8") as f:
        f.write(head)
        for chunk in chunks:
            end = start + duration * len(chunk) / total
            f.write(f"Dialogue: 0,{stamp(start)},{stamp(end)},Main,{chunk}\n")
            start = end


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def main():
    topic = os.environ.get("TOPIC", "").strip()
    if not topic:
        sys.exit("TOPIC is missing")
    duration = float(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", "voice.wav"]))
    with open("script.txt", encoding="utf-8-sig") as f:
        write_captions(narration(f.read()), duration)
    photos, credits = get_photos(topic)
    frames = int(duration / len(photos) * 30) + 1
    for i, photo in enumerate(photos):
        # Whole photo in the middle, blurred copy behind, slow zoom.
        graph = (
            "[0:v]split[a][b];"
            "[a]scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,boxblur=30:3[bg];"
            "[b]scale=1080:1920:force_original_aspect_ratio=decrease[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2,"
            f"zoompan=z='1+0.08*on/{frames}':x='iw/2-iw/zoom/2':"
            f"y='ih/2-ih/zoom/2':d={frames}:s=1080x1920:fps=30,format=yuv420p[v]"
        )
        ffmpeg("-i", photo, "-filter_complex", graph, "-map", "[v]",
               "-frames:v", str(frames), "-c:v", "libx264", "-preset", "veryfast",
               f"clip{i}.mp4")
    with open("clips.txt", "w") as f:
        f.writelines(f"file 'clip{i}.mp4'\n" for i in range(len(photos)))
    ffmpeg("-f", "concat", "-i", "clips.txt", "-i", "voice.wav",
           "-vf", "ass=captions.ass", "-c:v", "libx264", "-preset", "veryfast",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", "video.mp4")
    with open("credits.txt", "w", encoding="utf-8") as f:
        f.write("Photos from Wikimedia Commons (resized, with zoom and blur):\n")
        f.write("\n".join(credits) + "\n")
    print("Saved video.mp4 and credits.txt")


if __name__ == "__main__":
    main()
