"""Turn the approved script in script.txt into a Hindi voiceover (voice.wav)."""
import base64
import json
import os
import re
import subprocess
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


def eleven_voice(text, key):
    """ElevenLabs text-to-speech -> voice.wav (needs ffmpeg)."""
    voice_id = os.environ.get("ELEVENLABS_VOICE_ID", "").strip() or "JBFqnCBsd6RMkjVDRZzb"
    request = urllib.request.Request(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}?output_format=mp3_44100_128",
        data=json.dumps({"text": text, "model_id": "eleven_multilingual_v2"}).encode(),
        headers={"Content-Type": "application/json", "Accept": "audio/mpeg",
                 "xi-api-key": key})
    with urllib.request.urlopen(request, timeout=300) as response:
        mp3 = response.read()
    with open("voice.mp3", "wb") as f:
        f.write(mp3)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", "voice.mp3",
                    "-ar", "24000", "-ac", "1", "voice.wav"], check=True)
    print("Saved voice.wav (ElevenLabs)")


def main():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    eleven_key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    if not key and not eleven_key:
        sys.exit("GEMINI_API_KEY or ELEVENLABS_API_KEY is missing")
    with open("script.txt", encoding="utf-8-sig") as f:
        text = narration(f.read())
    if not text:
        sys.exit("script.txt has no narration")
    print(text)
    if eleven_key:
        return eleven_voice(text, eleven_key)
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
