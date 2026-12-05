"""Turn the approved script in script.txt into a Hindi voiceover (voice.wav)."""
import base64
import json
import os
import re
import sys
import urllib.request

MODEL = "gemini-3.8-flash-tts"
VOICE = "Kore"
STYLE = "engaging Hindi storyteller, clear, slightly suspenseful"


def narration(script):
    """Keep only the words to be spoken: no title, labels or fact list."""
    script = script.split("Facts to check")[0]
    lines = []
    for line in script.splitlines():
        line = line.replace("*", "").replace("#", "").strip()
        if line.startswith("शीर्षक"):
            continue
        line = re.sub(r"\[[^\]]*\]", "", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def get_json(request):
    with urllib.request.urlopen(request, timeout=300) as response:
        return json.load(response)


def main():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        sys.exit("GEMINI_API_KEY is missing")
    with open("script.txt", encoding="utf-8-sig") as f:
        text = narration(f.read())
    if not text:
        sys.exit("script.txt has no narration")
    print(text)
    body = {
        "contents": [{"role": "user", "parts": [
            {"text": text, "speech_metadata": {"style": STYLE}}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"voice": VOICE}},
        },
    }
    request = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
    )
    audio = get_json(request)["candidates"][0]["content"]["parts"][0]["inlineData"]["data"]
    with open("voice.wav", "wb") as f:
        f.write(base64.b64decode(audio))
    print("Saved voice.wav")


if __name__ == "__main__":
    main()
