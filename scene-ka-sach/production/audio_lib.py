"""Original, licence-free music beds and SFX synthesised with FFmpeg (no third-party music needed).
You can also drop licensed tracks into assets/music/<mood>/ with a licenses.json entry; those take priority."""
from __future__ import annotations
import json
import random
import subprocess
from pathlib import Path
from core.config import ROOT

MUSIC = ROOT / "assets" / "music"
SFX = ROOT / "assets" / "sfx"

# root frequencies + chord intervals (semitones) + pulse
MOODS = {
    "tense":     {"root": 55.0,  "chord": [0, 3, 7, 10], "pulse": 1.0, "lfo": 0.12},
    "curious":   {"root": 65.4,  "chord": [0, 4, 7, 11, 14], "pulse": 0.0, "lfo": 0.2},
    "uplifting": {"root": 73.4,  "chord": [0, 4, 7, 12, 16], "pulse": 2.0, "lfo": 0.25},
    "somber":    {"root": 49.0,  "chord": [0, 3, 7, 15], "pulse": 0.0, "lfo": 0.08},
    "neutral":   {"root": 61.7,  "chord": [0, 5, 7, 12], "pulse": 0.0, "lfo": 0.15},
    "energetic": {"root": 82.4,  "chord": [0, 4, 7, 12], "pulse": 2.0, "lfo": 0.5},
}


def _ff(args: list[str]) -> None:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def bed(mood: str, seconds: int = 64) -> Path:
    mood = mood if mood in MOODS else "neutral"
    lib = MUSIC / mood
    lic = MUSIC / "licenses.json"
    if lib.is_dir() and lic.exists():
        licensed = json.loads(lic.read_text())
        tracks = [p for p in sorted(lib.glob("*.mp3")) if p.name in licensed]
        if tracks:
            return random.Random(mood).choice(tracks)
    out = MUSIC / f"_gen_{mood}.m4a"
    if out.exists():
        return out
    m = MOODS[mood]
    terms = []
    for i, st in enumerate(m["chord"]):
        f = m["root"] * 2 ** (st / 12) * 2
        amp = 0.16 / (1 + i * 0.4)
        terms.append(f"{amp:.3f}*sin(2*PI*{f:.2f}*t)*(0.65+0.35*sin(2*PI*{m['lfo'] * (1 + i * 0.37):.3f}*t+{i}))")
        terms.append(f"{amp * 0.3:.3f}*sin(2*PI*{f * 2.003:.2f}*t)")
    if m["pulse"]:
        terms.append(f"0.35*sin(2*PI*{m['root']:.1f}*t)*exp(-9*mod(t,{1 / m['pulse']:.3f}))")
    expr = "+".join(terms)
    MUSIC.mkdir(parents=True, exist_ok=True)
    _ff(["-f", "lavfi", "-i", f"aevalsrc='{expr}':s=44100:d={seconds}",
         "-af", "lowpass=f=2400,aecho=0.8:0.7:120|260:0.25|0.18,afade=t=in:d=2,afade=t=out:st=%d:d=2,volume=0.9" % (seconds - 2),
         "-ac", "2", "-c:a", "aac", "-b:a", "160k", str(out)])
    return out


def sfx(name: str) -> Path | None:
    recipes = {
        "whoosh": ["-f", "lavfi", "-i", "anoisesrc=c=pink:d=0.7:a=0.5", "-af",
                   "highpass=f=400,lowpass=f=5000,afade=t=in:d=0.35,afade=t=out:st=0.35:d=0.35,volume=0.6"],
        "hit": ["-f", "lavfi", "-i", "aevalsrc='0.9*sin(2*PI*48*t)*exp(-6*t)+0.25*(random(0)-0.5)*exp(-25*t)':d=1.2", "-af", "lowpass=f=900"],
        "riser": ["-f", "lavfi", "-i", "anoisesrc=c=white:d=1.8:a=0.35", "-af",
                  "highpass=f=1200,afade=t=in:d=1.7:curve=exp,afade=t=out:st=1.7:d=0.1"],
        "camera": ["-f", "lavfi", "-i", "aevalsrc='(random(0)-0.5)*exp(-60*t)+0.5*(random(1)-0.5)*exp(-60*(t-0.09))*gte(t,0.09)':d=0.3"],
        "notification": ["-f", "lavfi", "-i", "aevalsrc='0.4*sin(2*PI*1318*t)*exp(-8*t)+0.4*sin(2*PI*1760*t)*exp(-8*(t-0.12))*gte(t,0.12)':d=0.7"],
    }
    if name not in recipes:
        return None
    out = SFX / f"{name}.wav"
    if not out.exists():
        SFX.mkdir(parents=True, exist_ok=True)
        _ff([*recipes[name], "-ar", "44100", "-ac", "2", str(out)])
    return out
