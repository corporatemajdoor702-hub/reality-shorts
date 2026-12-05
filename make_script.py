"""Turn a history topic (English Wikipedia title) into a Hindi Shorts script."""
import json
import os
import sys
import urllib.parse
import urllib.request

MODEL = "gemini-3.8-flash"

PROMPT = """You write Hindi YouTube Shorts about history.
Use ONLY facts found in SOURCE. If something is uncertain, say "माना जाता है".
Write in simple spoken Hindi (Devanagari), 40-50 seconds long.
Format:
शीर्षक: ...
[हुक] ...
[कहानी] ...
[मोड़] ...
[अंत] ... (end with a question for comments)
Then a section "Facts to check" listing each claim in English with the
SOURCE sentence that supports it.

SOURCE:
"""


def get_json(request):
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.load(response)


def wikipedia_text(title):
    query = urllib.parse.urlencode({
        "action": "query", "prop": "extracts", "explaintext": 1,
        "redirects": 1, "titles": title, "format": "json",
    })
    request = urllib.request.Request(
        "https://en.wikipedia.org/w/api.php?" + query,
        headers={"User-Agent": "history-shorts/0.1 (personal project)"},
    )
    page = next(iter(get_json(request)["query"]["pages"].values()))
    if not page.get("extract"):
        sys.exit(f"No Wikipedia article found for: {title}")
    return page["extract"][:12000]


def write_script(source, key):
    body = {"contents": [{"parts": [{"text": PROMPT + source}]}]}
    request = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
    )
    parts = get_json(request)["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts)


def main():
    topic = os.environ.get("TOPIC", "").strip()
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not topic or not key:
        sys.exit("TOPIC or GEMINI_API_KEY is missing")
    script = write_script(wikipedia_text(topic), key)
    link = "https://en.wikipedia.org/wiki/" + urllib.parse.quote(topic.replace(" ", "_"))
    result = f"{script}\n\nSource: {link}\n"
    print(result)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(result)


if __name__ == "__main__":
    main()
