"""Make an opinion Short about a reality show from the owner's own notes."""
import os
import re
import subprocess
import sys

import make_script
import make_video
import make_voice

PROMPT = """Write a Hindi YouTube Short (simple spoken Hindi, Devanagari,
at most 100 words) presenting the channel owner's opinion on a reality show.
Use ONLY the information in NOTES. Do not add events, names, quotes, rumours
or claims about anyone's private life or character. Present opinions as
opinions ("मेरी राय में"). No insults.
Format, with nothing else:
[हुक] ...
[राय] ...
[अंत] ... (ask viewers for their view)

NOTES:
"""


def main():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    topic = os.environ.get("TOPIC", "").strip()
    opinion = os.environ.get("OPINION", "").strip()
    if not key or not topic or not opinion:
        sys.exit("GEMINI_API_KEY, TOPIC or OPINION is missing")
    make_script.PROMPT = PROMPT
    script = make_script.write_script(f"Topic: {topic}\nMy view: {opinion}", key)
    with open("script.txt", "w", encoding="utf-8") as f:
        f.write(script)
    make_voice.main()
    duration = float(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", "voice.wav"]))
    make_video.write_captions(make_voice.narration(script), duration)
    title = re.sub(r"[{}\\\r\n]", " ", topic)
    with open("captions.ass", "a", encoding="utf-8") as f:
        # {\an8} puts the title at the top; \fs sets its size.
        f.write(f"Dialogue: 1,{make_video.stamp(0)},{make_video.stamp(duration)},"
                f"Main,{{\\an8\\fs86\\c&H00FFFF&}}{title}\n")
    make_video.ffmpeg(
        "-f", "lavfi", "-i",
        f"gradients=s=1080x1920:c0=0x2b0a4f:c1=0x0a2a5e:speed=0.01:r=30:d={duration}",
        "-i", "voice.wav", "-vf", "ass=captions.ass", "-c:v", "libx264",
        "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-shortest", "video.mp4")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(script)


if __name__ == "__main__":
    main()
