"""FFmpeg renderer: scene visuals + narration + music + SFX + subtitles -> final MP4.

Timeline model: each scene occupies a slot = narration duration + breathing pause. Video inputs are
slot + T long and xfaded at each slot boundary so picture and narration stay in sync.
"""
from __future__ import annotations
import json
import os
import subprocess
from pathlib import Path
from core import control
from core.config import ROOT, settings
from core.log import get
from production import audio_lib, subtitles, visuals
from production import brand as B

log = get("render")
FONTS_DIR = (ROOT / "assets" / "fonts").as_posix()


def _run(cmd: list[str], label: str) -> None:
    log.info("ffmpeg %s ...", label)
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg {label} failed: {r.stderr[-2500:]}")


def _esc(p: Path | str) -> str:
    # escape for filtergraph option values
    return str(p).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def preset() -> tuple[str, str]:
    return (os.environ.get("SSK_X264_PRESET", "medium"), os.environ.get("SSK_X264_CRF", "20"))


def motion(i: int, W: int, H: int, D: float, kind: str) -> str:
    Wb, Hb = int(W * 1.12) // 2 * 2, int(H * 1.12) // 2 * 2
    r = 1 / 1.12
    mode = i % 4
    if mode == 0:   # slow push-in
        z = f"({r:.4f}+{1 - r:.4f}*t/{D:.3f})"
        return (f"scale=w='max({W},2*trunc(({Wb}*{z}+3)/2))':h='max({H},2*trunc(({Hb}*{z}+3)/2))':eval=frame,"
                f"crop={W}:{H}")
    if mode == 2:   # slow pull-out
        z = f"(1-{1 - r:.4f}*t/{D:.3f})"
        return (f"scale=w='max({W},2*trunc(({Wb}*{z}+3)/2))':h='max({H},2*trunc(({Hb}*{z}+3)/2))':eval=frame,"
                f"crop={W}:{H}")
    if mode == 1:   # pan right
        return f"scale={Wb}:{Hb},crop={W}:{H}:x='({Wb}-{W})*t/{D:.3f}':y='({Hb}-{H})/2'"
    return f"scale={Wb}:{Hb},crop={W}:{H}:x='({Wb}-{W})*(1-t/{D:.3f})':y='({Hb}-{H})/2'"


def transitions(kind: str, section_change: bool, i: int) -> str:
    if kind == "short":
        return ["slideleft", "zoomin", "fade", "slideup"][i % 4]
    return "fadeblack" if section_change else ["fade", "fade", "smoothleft", "fade", "dissolve"][i % 5]


def render(script: dict, voice: dict, workdir: Path, video_id=None, context: dict | None = None) -> dict:
    control.check("render")
    kind = script["kind"]
    f = settings()["formats"][kind]
    W, H, fps = f["width"], f["height"], f["fps"]
    T = 0.25 if kind == "short" else 0.45
    pad = 0.12 if kind == "short" else 0.35
    scenes = script["scenes"]
    vmap = {s["n"]: s for s in voice["scenes"]}
    vis_dir = workdir / "visuals"
    vis_dir.mkdir(parents=True, exist_ok=True)

    # 1) visuals
    vis = [visuals.render_scene(sc, W, H, vis_dir / f"scene_{sc['n']:03d}.jpg", video_id, context) for sc in scenes]

    # 2) timeline
    slots = [vmap[sc["n"]]["duration"] + pad for sc in scenes]
    starts = [sum(slots[:i]) for i in range(len(slots))]
    total = sum(slots)

    # 3) narration track
    narr = workdir / "narration.wav"
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    fl = []
    for i, sc in enumerate(scenes):
        cmd += ["-i", vmap[sc["n"]]["audio"]]
        fl.append(f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo,apad=whole_dur={slots[i]:.3f}[a{i}]")
    fl.append("".join(f"[a{i}]" for i in range(len(scenes))) + f"concat=n={len(scenes)}:v=0:a=1[out]")
    _run(cmd + ["-filter_complex", ";".join(fl), "-map", "[out]", str(narr)], "narration")

    # 4) music (mood segments) + sfx + ducking + loudness
    segs = []
    for i, sc in enumerate(scenes):
        mood = sc.get("music_mood") or "neutral"
        if segs and segs[-1][0] == mood:
            segs[-1][2] += slots[i]
        else:
            segs.append([mood, starts[i], slots[i]])
    mix = workdir / "mix.wav"
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(narr)]
    fl = []
    for j, (mood, st, ln) in enumerate(segs):
        cmd += ["-stream_loop", "-1", "-i", str(audio_lib.bed(mood))]
        fo = max(0.0, ln - 1.5)
        fl.append(f"[{j + 1}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{ln:.3f},asetpts=PTS-STARTPTS,"
                  f"afade=t=in:d=1.2,afade=t=out:st={fo:.3f}:d=1.5[m{j}]")
    fl.append("".join(f"[m{j}]" for j in range(len(segs))) + f"concat=n={len(segs)}:v=0:a=1,volume={settings()['audio']['music_db']}dB[mus]")
    k = len(segs) + 1
    sfx_labels = []
    for i, sc in enumerate(scenes):
        p = audio_lib.sfx((sc.get("sfx") or "none").lower())
        if p and i > 0:
            cmd += ["-i", str(p)]
            ms = int(max(0, starts[i] - 0.25) * 1000)
            fl.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,volume=-9dB,adelay={ms}|{ms}[s{k}]")
            sfx_labels.append(f"[s{k}]")
            k += 1
    fl.append("[0:a]asplit=2[nar][key]")
    fl.append("[mus][key]sidechaincompress=threshold=0.02:ratio=10:attack=15:release=450:makeup=1[duck]")
    ins = "[nar][duck]" + "".join(sfx_labels)
    fl.append(f"{ins}amix=inputs={2 + len(sfx_labels)}:normalize=0:duration=first,"
              f"highpass=f=60,acompressor=threshold=-18dB:ratio=2.5:attack=10:release=200[outa]")
    _run(cmd + ["-filter_complex", ";".join(fl), "-map", "[outa]", "-t", f"{total:.3f}", str(mix)], "music+sfx mix")

    # 5) subtitles
    scene_words = [(starts[i], [tuple(w) for w in vmap[sc["n"]]["words"]]) for i, sc in enumerate(scenes)]
    ass = subtitles.build(scene_words, W, H, kind, workdir / "subs.ass")

    # 6) logo bug
    logo = workdir / "logo_bug.png"
    B.logo_mark(96 if kind == "short" else 72).save(logo)

    intro = ROOT / "assets" / "brand" / "intro.mp4"
    outro = ROOT / "assets" / "brand" / "outro.mp4"
    use_bookends = kind == "long" and intro.exists() and outro.exists()

    # 7) video graph
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    fl = []
    n = len(scenes)
    for i, v in enumerate(vis):
        D = slots[i] + (T if i < n - 1 else 0)
        if v.get("video"):  # stock b-roll clip: loop if shorter than the scene, cover-crop, slight dim for subtitles
            cmd += ["-stream_loop", "-1", "-t", f"{D:.3f}", "-i", v["path"]]
            fl.append(f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                      f"eq=brightness=-0.06:saturation=0.9,fps={fps},format=yuv420p,setsar=1,"
                      f"trim=duration={D:.3f},setpts=PTS-STARTPTS[v{i}]")
        else:
            cmd += ["-loop", "1", "-framerate", str(fps), "-t", f"{D:.3f}", "-i", v["path"]]
            fl.append(f"[{i}:v]{motion(i, W, H, D, kind)},fps={fps},format=yuv420p,setsar=1,setpts=PTS-STARTPTS[v{i}]")
    cur = "v0"
    for i in range(1, n):
        sec_change = scenes[i].get("section") != scenes[i - 1].get("section")
        fl.append(f"[{cur}][v{i}]xfade=transition={transitions(kind, sec_change, i)}:duration={T}:offset={starts[i]:.3f}[x{i}]")
        cur = f"x{i}"
    cmd += ["-loop", "1", "-i", str(logo)]
    li = n
    ly = 220 if kind == "short" else 36
    fl.append(f"[{li}:v]format=rgba,colorchannelmixer=aa=0.85[logo]")
    fl.append(f"[{cur}][logo]overlay=x=W-w-36:y={ly}:shortest=1,subtitles='{_esc(ass)}':fontsdir='{_esc(FONTS_DIR)}'[main]")
    ai = n + 1
    cmd += ["-i", str(mix)]
    audio_map = f"{ai}:a"
    intro_dur = 0.0
    if use_bookends:
        cmd += ["-i", str(intro), "-i", str(outro)]
        ii, oi = n + 2, n + 3
        intro_dur = float(json.loads((ROOT / "assets" / "brand" / "bookends.json").read_text())["intro"])
        fl.append(f"[{ii}:v]fps={fps},format=yuv420p,setsar=1[iv];[{oi}:v]fps={fps},format=yuv420p,setsar=1[ov]")
        fl.append(f"[{ii}:a]aresample=48000,aformat=channel_layouts=stereo[ia];[{oi}:a]aresample=48000,aformat=channel_layouts=stereo[oa];"
                  f"[{ai}:a]aformat=channel_layouts=stereo[ma]")
        fl.append("[iv][ia][main][ma][ov][oa]concat=n=3:v=1:a=1[vout][apre]")
        fl.append("[apre]loudnorm=I=%d:TP=-1.5:LRA=11,aresample=48000[aout]" % settings()["audio"]["target_lufs"])
    else:
        fl.append("[main]scale=out_range=tv,format=yuv420p[vout]")  # full-range JPEG inputs would tag output yuvj420p
        fl.append(f"[{ai}:a]loudnorm=I=%d:TP=-1.5:LRA=11,aresample=48000[aout]" % settings()["audio"]["target_lufs"])
    audio_map = "[aout]"
    out = workdir / f"final_{kind}.mp4"
    pr, crf = preset()
    _run(cmd + ["-filter_complex", ";".join(fl), "-map", "[vout]", "-map", audio_map,
                "-c:v", "libx264", "-preset", pr, "-crf", crf, "-pix_fmt", "yuv420p", "-color_range", "tv", "-r", str(fps),
                "-profile:v", "high", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart",
                str(out)], "final video")

    # chapters (long only): first scene of each section
    chapters = []
    if kind == "long":
        names = {"hook": "Shuruaat", "intro": "Kaun hai yeh?", "background": "Background", "career_start": "Career ki shuruaat",
                 "turning_points": "Turning points", "rise": "Rise to fame", "developments": "Badi developments",
                 "controversy": "Controversies", "business": "Business & paisa", "current": "Aaj kahan hain",
                 "conclusion": "Scene ka sach"}
        last = None
        for i, sc in enumerate(scenes):
            s = sc.get("section")
            if s != last:
                chapters.append({"t": 0.0 if not chapters else round(starts[i] + intro_dur, 1), "title": names.get(s, s.title())})
                last = s
    srt = subtitles.to_srt(scene_words, workdir / "captions.srt", offset=intro_dur)
    meta = {"path": str(out), "kind": kind, "expected_duration": total + (intro_dur + _bookend("outro") if use_bookends else 0),
            "chapters": chapters, "captions": str(srt), "visuals": vis, "intro_offset": intro_dur,
            "voice_providers": voice["providers"]}
    (workdir / "render.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def _bookend(name: str) -> float:
    p = ROOT / "assets" / "brand" / "bookends.json"
    return float(json.loads(p.read_text())[name]) if p.exists() else 0.0
