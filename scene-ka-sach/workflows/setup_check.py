"""`python cli.py check-setup` — tests each integration with a real, cheap request and reports status."""
from __future__ import annotations
import shutil
from core.config import ROOT, env
from core.http import request


def _ok(name, good, detail=""):
    print(f"[{'OK ' if good else 'XX '}] {name}{' — ' + detail if detail else ''}")


def gemini_probe():
    """One tiny request per capability the pipeline needs; prints which quota blocks (if any)."""
    from agents.llm import quota_detail
    from core.config import settings
    g = settings()["gemini"]
    k = env("GEMINI_API_KEY")
    url = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
    probes = [
        ("Gemini text", g["model_text"], {"contents": [{"parts": [{"text": "Reply with OK"}]}]}),
        ("Gemini + Google Search grounding", g["model_research"],
         {"contents": [{"parts": [{"text": "One headline about Bigg Boss this week. 10 words."}]}], "tools": [{"google_search": {}}]}),
        ("Gemini TTS", g["model_tts"], {"contents": [{"parts": [{"text": "Namaskar.", "speech_metadata": {"style": "calm"}}]}],
                                        "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {"voiceConfig": {"voice": g["tts_voice"]}}}}),
    ]
    for name, model, body in probes:
        try:
            r = request("POST", url.format(model), headers={"x-goog-api-key": k}, json=body, retries=0, timeout=120)
        except Exception as e:  # a slow/unreachable probe is reported, never fatal
            _ok(f"{name} ({model})", False, f"no response: {type(e).__name__}")
            continue
        _ok(f"{name} ({model})", r.ok, "HTTP 200" if r.ok else f"HTTP {r.status_code}: {quota_detail(r)}")


def run():
    _ok("ffmpeg", bool(shutil.which("ffmpeg")), shutil.which("ffmpeg") or "install FFmpeg and add to PATH")
    _ok("fonts", (ROOT / "assets/fonts/Anton-Regular.ttf").exists())
    k = env("GEMINI_API_KEY")
    if k:
        r = request("GET", "https://generativelanguage.googleapis.com/v1beta/models", params={"key": k}, retries=1)
        _ok("Gemini API", r.ok, f"HTTP {r.status_code}")
    else:
        _ok("Gemini API", False, "GEMINI_API_KEY missing")
    if env("GEMINI_API_KEY") and r.ok:
        names = sorted(m["name"].split("/")[-1] for m in r.json().get("models", [])
                       if "generateContent" in m.get("supportedGenerationMethods", []))
        print("     models: " + ", ".join(names))
    if env("GEMINI_API_KEY") and env("SSK_SKIP_PROBES") != "1":
        gemini_probe()  # costs 3 requests of the free-tier daily allowance
    if env("ANTHROPIC_API_KEY"):
        try:
            import anthropic
            ids = [m.id for m in anthropic.Anthropic(max_retries=1).models.list(limit=20)]
            from core.config import settings
            want = settings()["claude"]["model"]
            _ok("Claude API", want in ids, f"{want} {'available' if want in ids else 'NOT in ' + ', '.join(ids[:8])}")
        except Exception as e:
            _ok("Claude API", False, f"{type(e).__name__}: {str(e)[:160]}")
    else:
        _ok("Claude API", False, "ANTHROPIC_API_KEY not set (optional — Gemini writes scripts instead)")
    k = env("ELEVENLABS_API_KEY")
    if k:
        r = request("GET", "https://api.elevenlabs.io/v1/user/subscription", headers={"xi-api-key": k}, retries=1)
        if r.ok:
            j = r.json()
            _ok("ElevenLabs", True, f"plan {j.get('tier')}, chars {j.get('character_count')}/{j.get('character_limit')}")
        else:
            _ok("ElevenLabs", False, f"HTTP {r.status_code}")
        vid = env("ELEVENLABS_VOICE_ID")
        if vid:
            r = request("GET", f"https://api.elevenlabs.io/v1/voices/{vid}", headers={"xi-api-key": k}, retries=1)
            _ok("ElevenLabs voice", r.ok, (r.json().get("name") if r.ok else f"HTTP {r.status_code}"))
        else:
            _ok("ElevenLabs voice", False, "ELEVENLABS_VOICE_ID missing")
    else:
        _ok("ElevenLabs", False, "ELEVENLABS_API_KEY missing")
    if env("IG_ACCESS_TOKEN"):
        try:
            from publishing import instagram
            acc = instagram.account()
            _ok("Instagram", True, f"@{acc.get('username')} (id {acc.get('user_id')})")
        except Exception as e:
            _ok("Instagram", False, str(e)[:200])
    else:
        _ok("Instagram", False, "IG_ACCESS_TOKEN not set (Reels cross-posting off)")
    from production import visuals
    got = visuals.commons_video("film camera")
    _ok("Commons video b-roll", bool(got), f"{got['path'].name} ({got['license']}, {got['path'].stat().st_size // 1024} KB)" if got else "no clip found")
    k = env("PIXABAY_API_KEY")
    if k:
        r = request("GET", "https://pixabay.com/api/videos/", params={"key": k, "q": "city", "per_page": 3}, retries=1)
        _ok("Pixabay videos", r.ok, f"{r.json().get('totalHits', 0)} hits" if r.ok else f"HTTP {r.status_code}")
    else:
        _ok("Pixabay videos", False, "PIXABAY_API_KEY missing (free; stock b-roll clips)")
    k = env("PEXELS_API_KEY")
    if k:
        r = request("GET", "https://api.pexels.com/v1/search", headers={"Authorization": k}, params={"query": "mumbai", "per_page": 1}, retries=1)
        _ok("Pexels", r.ok, f"HTTP {r.status_code}")
    else:
        _ok("Pexels", False, "PEXELS_API_KEY missing (optional, free)")
    try:
        r = request("GET", "https://commons.wikimedia.org/w/api.php", params={"action": "query", "format": "json", "meta": "siteinfo"},
                    headers={"User-Agent": "SceneKaSachBot/1.0"}, retries=1)
        _ok("Wikimedia Commons", r.ok)
    except Exception as e:
        _ok("Wikimedia Commons", False, str(e)[:80])
    try:
        from publishing import youtube
        ch = youtube.channel_info()
        _ok("YouTube OAuth", True, f"{ch['snippet']['title']} ({ch['id']})")
    except Exception as e:
        _ok("YouTube OAuth", False, str(e)[:120])
