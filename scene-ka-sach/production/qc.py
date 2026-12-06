"""Technical QC of a rendered video. Any failure => video is held, never published."""
from __future__ import annotations
import json
import re
import subprocess
from pathlib import Path
from core.config import settings


def probe(p: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(p)],
                         capture_output=True, text=True)
    return json.loads(out.stdout or "{}")


def check(path: str, kind: str, expected: float | None = None) -> dict:
    p = Path(path)
    errs, warns, info = [], [], {}
    if not p.exists() or p.stat().st_size < 10_000:
        return {"ok": False, "errors": ["file missing or empty"], "warnings": [], "info": {}}
    j = probe(p)
    v = next((s for s in j.get("streams", []) if s["codec_type"] == "video"), None)
    a = next((s for s in j.get("streams", []) if s["codec_type"] == "audio"), None)
    f = settings()["formats"][kind]
    dur = float(j.get("format", {}).get("duration", 0))
    info.update(duration=round(dur, 2), size_mb=round(p.stat().st_size / 1e6, 1))
    if not v:
        errs.append("no video stream")
    else:
        info["resolution"] = f"{v['width']}x{v['height']}"
        if (v["width"], v["height"]) != (f["width"], f["height"]):
            errs.append(f"resolution {v['width']}x{v['height']} != {f['width']}x{f['height']}")
        if v.get("pix_fmt") != "yuv420p":
            errs.append(f"pix_fmt {v.get('pix_fmt')}")
    if not a:
        errs.append("no audio stream")
    if expected and abs(dur - expected) > 1.5:
        errs.append(f"duration {dur:.1f}s differs from expected {expected:.1f}s")
    if kind == "long":
        lo, hi = f["target_minutes"]
        if dur < lo * 60 * 0.95:
            errs.append(f"long video too short: {dur / 60:.1f} min (< {lo})")
        elif dur > hi * 60 * 1.1:
            warns.append(f"long video longer than target: {dur / 60:.1f} min")
    else:
        if dur > 180:
            errs.append("short exceeds 3 minutes")
        lo, hi = f["target_seconds"]
        if not (lo * 0.9 <= dur <= hi * 1.05):
            warns.append(f"short duration {dur:.0f}s outside target {lo}-{hi}s")
    # full decode + loudness + black/silence detection in one pass
    r = subprocess.run(["ffmpeg", "-v", "error", "-hide_banner", "-nostats", "-i", str(p), "-filter_complex",
                        "[0:v]blackdetect=d=2:pix_th=0.06[vo];[0:a]ebur128=framelog=quiet,silencedetect=n=-45dB:d=3[ao]",
                        "-map", "[vo]", "-map", "[ao]", "-f", "null", "-"],
                       capture_output=True, text=True)
    log = r.stderr
    decode_errs = [l for l in log.splitlines() if "error" in l.lower() and "blackdetect" not in l]
    if r.returncode != 0 or decode_errs:
        errs.append("decode errors: " + "; ".join(decode_errs[:3]))
    r2 = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(p), "-filter_complex",
                         "[0:v]blackdetect=d=2:pix_th=0.06[vo];[0:a]ebur128=framelog=quiet,silencedetect=n=-45dB:d=3[ao]",
                         "-map", "[vo]", "-map", "[ao]", "-f", "null", "-"], capture_output=True, text=True)
    log = r2.stderr
    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", log)
    if m:
        lufs = float(m[-1])
        info["lufs"] = lufs
        tgt = settings()["audio"]["target_lufs"]
        if abs(lufs - tgt) > 2.0:
            errs.append(f"loudness {lufs} LUFS (target {tgt})")
    blacks = re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", log)
    if blacks:
        errs.append(f"black segments: {blacks[:3]}")
    sil = re.findall(r"silence_duration: ([\d.]+)", log)
    if sil:
        errs.append(f"silences > 3s: {sil[:3]}")
    return {"ok": not errs, "errors": errs, "warnings": warns, "info": info}
