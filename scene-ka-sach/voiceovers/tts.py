"""Voiceover generation.

Providers:
  elevenlabs — production. Uses /with-timestamps so subtitles are aligned to real speech.
  espeak     — offline TEST voice only; anything voiced with it is blocked from publishing.
Audio for identical (text, voice, settings) is cached, so re-renders never pay twice.
"""
from __future__ import annotations
import base64
import hashlib
import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from core import budget, control
from core.config import ROOT, env, settings
from core.http import request
from core.log import get

log = get("tts")
CACHE = ROOT / "voiceovers" / "cache"
PRON_FILE = ROOT / "config" / "pronunciations.json"
EL_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice}/with-timestamps"


class TTSError(RuntimeError):
    pass


@dataclass
class Clip:
    path: Path
    duration: float
    words: list[tuple[str, float, float]]   # (original word, start, end) relative to clip
    provider: str


def ffprobe_duration(p: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                         capture_output=True, text=True, check=True).stdout.strip()
    return float(out)


def pronunciations(extra: dict | None = None) -> dict:
    base = json.loads(PRON_FILE.read_text(encoding="utf-8")) if PRON_FILE.exists() else {}
    base.update(extra or {})
    return base


def apply_pron(text: str, pron: dict) -> str:
    for name, ph in sorted(pron.items(), key=lambda kv: -len(kv[0])):
        text = re.sub(rf"\b{re.escape(name)}\b", ph, text)
    return text


def _word_times_from_chars(chars: list[str], starts: list[float], ends: list[float]) -> list[tuple[str, float, float]]:
    words, cur, s0, e0 = [], "", None, 0.0
    for ch, s, e in zip(chars, starts, ends):
        if ch.isspace():
            if cur:
                words.append((cur, s0, e0))
            cur, s0 = "", None
        else:
            if s0 is None:
                s0 = s
            cur += ch
            e0 = e
    if cur:
        words.append((cur, s0, e0))
    return words


def _map_words(original: str, spoken_words: list[tuple[str, float, float]], dur: float) -> list[tuple[str, float, float]]:
    ow = original.split()
    if not ow:
        return []
    if len(ow) == len(spoken_words):
        return [(w, s, e) for w, (_, s, e) in zip(ow, spoken_words)]
    # proportional fallback (pronunciation substitutions changed word count / no alignment)
    if spoken_words:
        t0, t1 = spoken_words[0][1], spoken_words[-1][2]
    else:
        t0, t1 = 0.05, max(0.1, dur - 0.05)
    total = sum(len(w) + 1 for w in ow)
    out, acc = [], 0
    for w in ow:
        s = t0 + (t1 - t0) * acc / total
        acc += len(w) + 1
        out.append((w, s, t0 + (t1 - t0) * acc / total))
    return out


def synth(text: str, out: Path, kind: str, prev_text: str = "", next_text: str = "", pron: dict | None = None) -> Clip:
    control.check("voiceover")
    provider = resolve_provider()
    spoken = apply_pron(text, pronunciations(pron))
    el = settings()["elevenlabs"]
    voice = (env("ELEVENLABS_VOICE_ID_SHORTS") if kind == "short" else None) or env("ELEVENLABS_VOICE_ID") or "espeak"
    vs = el["voice_settings"][kind]
    h = hashlib.sha256(json.dumps([provider, spoken, voice, vs, el["model_id"], prev_text[-200:], next_text[:200]]).encode()).hexdigest()[:24]
    CACHE.mkdir(parents=True, exist_ok=True)
    cached_audio, cached_meta = CACHE / f"{h}.mp3", CACHE / f"{h}.json"
    if cached_audio.exists() and cached_meta.exists():
        meta = json.loads(cached_meta.read_text())
        shutil.copy(cached_audio, out)
        return Clip(out, meta["duration"], [tuple(w) for w in meta["words"]], meta["provider"])

    if provider == "elevenlabs":
        key = env("ELEVENLABS_API_KEY")
        if not key or voice == "espeak":
            raise TTSError("ELEVENLABS_API_KEY / ELEVENLABS_VOICE_ID missing")
        budget.guard("elevenlabs", budget.elevenlabs_cost(len(spoken)))
        body = {"text": spoken, "model_id": el["model_id"],
                "voice_settings": {k: v for k, v in vs.items()},
                "previous_text": apply_pron(prev_text, pronunciations(pron))[-500:] or None,
                "next_text": apply_pron(next_text, pronunciations(pron))[:500] or None}
        r = request("POST", EL_URL.format(voice=voice), params={"output_format": el["output_format"]},
                    headers={"xi-api-key": key, "Content-Type": "application/json"}, json=body, timeout=180)
        if r.status_code != 200:
            raise TTSError(f"ElevenLabs HTTP {r.status_code}: {r.text[:300]}")
        j = r.json()
        out.write_bytes(base64.b64decode(j["audio_base64"]))
        al = j.get("alignment") or {}
        sw = _word_times_from_chars(al.get("characters", []), al.get("character_start_times_seconds", []),
                                    al.get("character_end_times_seconds", []))
        budget.record("elevenlabs", "tts", len(spoken), "chars", budget.elevenlabs_cost(len(spoken)), out.name)
    elif provider == "gemini":
        _gemini_tts(spoken, out, kind)
        sw = []
    elif provider == "espeak":
        wav = out.with_suffix(".wav")
        rate = "165" if kind == "short" else "150"
        subprocess.run(["espeak-ng", "-v", "en-029", "-s", rate, "-w", str(wav), spoken], check=True, capture_output=True)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-ar", "44100", "-ac", "1", "-b:a", "128k", str(out)], check=True)
        wav.unlink(missing_ok=True)
        sw = []
    else:
        raise TTSError(f"unknown TTS provider {provider}")
    dur = ffprobe_duration(out)
    wt = _map_words(text, sw, dur)
    shutil.copy(out, cached_audio)
    cached_meta.write_text(json.dumps({"duration": dur, "words": wt, "provider": provider}))
    return Clip(out, dur, wt, provider)


def resolve_provider() -> str:
    p = env("SSK_TTS_PROVIDER") or settings()["providers"]["tts"]
    if p == "auto":
        free = env("ELEVENLABS_FREE") == "1"   # free plan: 10k chars/month, attribution, non-commercial -> not viable
        p = "elevenlabs" if env("ELEVENLABS_API_KEY") and env("ELEVENLABS_VOICE_ID") and not free else "gemini"
    return p


def _gemini_tts(text: str, out: Path, kind: str) -> None:
    key = env("GEMINI_API_KEY")
    if not key:
        raise TTSError("GEMINI_API_KEY missing for Gemini TTS")
    g = settings()["gemini"]
    rate = budget.cfg()["rates_usd"]["gemini_tts_per_1k_chars"]
    est = budget.usd(len(text) / 1000 * rate)
    budget.guard("gemini_tts", est)
    # shape 1 = the one proven in this repo's existing bot; shape 2 = older documented prebuiltVoiceConfig form
    bodies = [
        {"contents": [{"role": "user", "parts": [{"text": text, "speech_metadata": {"style": g["tts_style"][kind]}}]}],
         "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {"voiceConfig": {"voice": g["tts_voice"]}}}},
        {"contents": [{"role": "user", "parts": [{"text": f"Read aloud in this style: {g['tts_style'][kind]}.\n\n{text}"}]}],
         "generationConfig": {"responseModalities": ["AUDIO"],
                              "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": g["tts_voice"]}}}}},
    ]
    last = ""
    for attempt in range(4):
        body = bodies[1] if attempt == 1 and last.startswith("HTTP 400") else bodies[0] if attempt != 3 else bodies[1]
        r = request("POST", f"https://generativelanguage.googleapis.com/v1beta/models/{g['model_tts']}:generateContent",
                    headers={"x-goog-api-key": key, "Content-Type": "application/json"}, json=body, timeout=300)
        if r.status_code == 200:
            try:
                part = r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
                break
            except (KeyError, IndexError):
                last = f"no audio in response: {r.text[:200]}"
        else:
            last = f"HTTP {r.status_code}: {r.text[:300]}"
        log.warning("gemini tts attempt %d failed: %s", attempt + 1, last)
    else:
        raise TTSError(f"Gemini TTS failed: {last}")
    raw = base64.b64decode(part["data"])
    mime = part.get("mimeType", "")
    tmp = out.with_suffix(".raw")
    tmp.write_bytes(raw)
    if "l16" in mime.lower() or "pcm" in mime.lower():
        m = re.search(r"rate=(\d+)", mime)
        src = ["-f", "s16le", "-ar", m.group(1) if m else "24000", "-ac", "1", "-i", str(tmp)]
    else:
        src = ["-i", str(tmp)]
    # trim leading/trailing silence so scene timing stays tight
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *src, "-af",
                    "silenceremove=start_periods=1:start_threshold=-50dB,areverse,silenceremove=start_periods=1:start_threshold=-50dB,areverse",
                    "-ar", "44100", "-ac", "1", "-b:a", "128k", str(out)], check=True)
    tmp.unlink(missing_ok=True)
    budget.record("gemini_tts", "tts", len(text), "chars", est, out.name)


def voice_script(script: dict, workdir: Path) -> dict:
    """Synthesize every scene. Returns timing map stored next to the script."""
    kind = script["kind"]
    adir = workdir / "audio"
    adir.mkdir(parents=True, exist_ok=True)
    scenes = script["scenes"]
    timings, providers = [], set()
    if resolve_provider() == "gemini":
        timings = _batched_gemini(script, adir, kind)
        meta = {"providers": ["gemini"], "scenes": timings, "total": sum(t["duration"] for t in timings)}
        (workdir / "voice.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        return meta
    for i, sc in enumerate(scenes):
        clip = synth(sc["narration"], adir / f"scene_{sc['n']:03d}.mp3", kind,
                     prev_text=scenes[i - 1]["narration"] if i else "",
                     next_text=scenes[i + 1]["narration"] if i + 1 < len(scenes) else "",
                     pron=script.get("pronunciations"))
        providers.add(clip.provider)
        timings.append({"n": sc["n"], "audio": str(clip.path), "duration": clip.duration, "words": clip.words})
    meta = {"providers": sorted(providers), "scenes": timings,
            "total": sum(t["duration"] for t in timings)}
    (workdir / "voice.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def silences(path: Path, noise_db: int = -35, min_d: float = 0.18) -> list[tuple[float, float]]:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af",
                        f"silencedetect=n={noise_db}dB:d={min_d}", "-f", "null", "-"], capture_output=True, text=True)
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    return list(zip(starts, ends))


def split_points(texts: list[str], dur: float, sil: list[tuple[float, float]], window: float = 2.5) -> list[float]:
    """Cut times between consecutive texts: the pause nearest each proportional boundary."""
    total = sum(len(t) for t in texts) or 1
    cuts, acc, last = [], 0, 0.0
    for t in texts[:-1]:
        acc += len(t)
        guess = dur * acc / total
        cands = [((a + b) / 2) for a, b in sil if last + 0.5 < (a + b) / 2 < dur - 0.3 and abs((a + b) / 2 - guess) <= window]
        cut = min(cands, key=lambda m: abs(m - guess)) if cands else guess
        cuts.append(cut)
        last = cut
    return cuts


def _batched_gemini(script: dict, adir: Path, kind: str, max_chars: int = 950) -> list[dict]:
    """Fewer TTS requests (free-tier friendly): group scenes, synthesize once, split at pauses."""
    scenes = script["scenes"]
    pron = pronunciations(script.get("pronunciations"))
    groups, cur, n = [], [], 0
    for sc in scenes:
        if cur and n + len(sc["narration"]) > max_chars:
            groups.append(cur)
            cur, n = [], 0
        cur.append(sc)
        n += len(sc["narration"])
    if cur:
        groups.append(cur)
    timings = []
    for gi, grp in enumerate(groups):
        texts = [apply_pron(sc["narration"], pron) for sc in grp]
        joined = "\n\n".join(texts)
        h = hashlib.sha256(json.dumps(["gemini-batch", joined, kind, settings()["gemini"]["tts_voice"]]).encode()).hexdigest()[:24]
        CACHE.mkdir(parents=True, exist_ok=True)
        cached = CACHE / f"{h}.mp3"
        whole = adir / f"group_{gi:02d}.mp3"
        if cached.exists():
            shutil.copy(cached, whole)
        else:
            control.check("voiceover")
            _gemini_tts(joined, whole, kind)
            shutil.copy(whole, cached)
        dur = ffprobe_duration(whole)
        cuts = split_points(texts, dur, silences(whole)) if len(grp) > 1 else []
        bounds = [0.0] + cuts + [dur]
        for sc, a, b in zip(grp, bounds, bounds[1:]):
            outp = adir / f"scene_{sc['n']:03d}.mp3"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(whole), "-ss", f"{a:.3f}", "-to", f"{b:.3f}",
                            "-af", "afade=t=in:d=0.03", "-ar", "44100", "-ac", "1", "-b:a", "128k", str(outp)], check=True)
            d = ffprobe_duration(outp)
            timings.append({"n": sc["n"], "audio": str(outp), "duration": d, "words": _map_words(sc["narration"], [], d)})
    return timings
