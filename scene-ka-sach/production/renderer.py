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
from production import mascot, audio_lib, excerpts, subtitles, visuals
from production import brand as B

log = get("render")
FONTS_DIR = (ROOT / "assets" / "fonts").as_posix()


def _run(cmd: list[str], label: str) -> None:
    log.info("ffmpeg %s ...", label)
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg {label} failed (exit {r.returncode}): {r.stderr[-2500:]}")


def _esc(p: Path | str) -> str:
    # escape for filtergraph option values
    return str(p).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def preset() -> tuple[str, str]:
    return (os.environ.get("SSK_X264_PRESET", "medium"), os.environ.get("SSK_X264_CRF", "20"))


def motion(i: int, W: int, H: int, D: float, kind: str) -> str:
    Wb, Hb = int(W * 1.12) // 2 * 2, int(H * 1.12) // 2 * 2
    r = 1 / 1.12
    mode = i % 4
    beat = 2.6 if kind == "short" else 3.6
    # punch-in cut every beat on longer stills (zoom jumps 8% and back) so the picture never sits still
    punch = f"*(1+0.08*mod(floor(t/{beat}),2))" if D > beat * 1.6 else ""
    if mode == 0:   # slow push-in
        z = f"({r:.4f}+{1 - r:.4f}*t/{D:.3f}){punch}"
        return (f"scale=w='max({W},2*trunc(({Wb}*{z}+3)/2))':h='max({H},2*trunc(({Hb}*{z}+3)/2))':eval=frame,"
                f"crop={W}:{H}")
    if mode == 2:   # slow pull-out
        z = f"(1-{1 - r:.4f}*t/{D:.3f}){punch}"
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

    # 2b) credited excerpts from the subject's own YouTube uploads (owner opt-in; never breaks the render)
    try:
        ctx = context or {}
        ex = excerpts.plan(scenes, slots, ctx.get("subject", ""), ctx.get("title", ""), workdir, video_id)
    except Exception as e:  # noqa: BLE001
        log.warning("excerpts skipped: %s", e)
        ex = {}
    for i, v in ex.items():
        D = slots[i] + (T if i < len(scenes) - 1 else 0)
        try:
            parts = [(Path(p), sec) for p, sec in v.get("parts") or [(v["path"], v["seconds"])]]
            v["audio_parts"] = [(str(p), sec) for p, sec in parts if _has_audio(p)] if len(parts) else []
            v["path"] = str(frame_excerpt(parts, v["credit"], W, H, fps, D,
                                          vis_dir / f"scene_{scenes[i]['n']:03d}_excerpt.mp4"))
            v["prepared"] = True
            vis[i] = v
        except Exception as e:  # noqa: BLE001
            log.warning("excerpt framing failed for scene %s: %s", scenes[i]["n"], e)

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
    db_ = settings().get("excerpts", {}).get("audio_db", -16)
    for i, v in ex.items():  # excerpt's original sound, quietly under the narration
        off = starts[i]
        for raw, sec in v.get("audio_parts", []):
            cmd += ["-i", raw]
            ms = int(off * 1000)
            fl.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{sec:.3f},asetpts=PTS-STARTPTS,"
                      f"afade=t=in:d=0.25,afade=t=out:st={max(0.0, sec - 0.4):.3f}:d=0.4,volume={db_}dB,"
                      f"adelay={ms}|{ms}[s{k}]")
            sfx_labels.append(f"[s{k}]")
            k += 1
            off += sec
    fl.append("[0:a]asplit=2[nar][key]")
    fl.append("[mus][key]sidechaincompress=threshold=0.02:ratio=10:attack=15:release=450:makeup=1[duck]")
    ins = "[nar][duck]" + "".join(sfx_labels)
    fl.append(f"{ins}amix=inputs={2 + len(sfx_labels)}:normalize=0:duration=first,"
              f"highpass=f=60,acompressor=threshold=-18dB:ratio=2.5:attack=10:release=200[outa]")
    _run(cmd + ["-filter_complex", ";".join(fl), "-map", "[outa]", "-t", f"{total:.3f}", str(mix)], "music+sfx mix")

    # 5) subtitles
    scene_words = [(starts[i], [tuple(w) for w in vmap[sc["n"]]["words"]]) for i, sc in enumerate(scenes)]
    # animated headlines on scenes whose picture carries no text of its own (photos, b-roll, real clips)
    heads = []
    for i, sc in enumerate(scenes):
        vt = (sc.get("visual") or {}).get("type")
        if sc.get("on_screen_text") and (vt in ("photo", "stock", "clip") or vis[i].get("video") or vis[i].get("prepared")):
            s0 = starts[i] + (T if i else 0) + 0.15
            heads.append((s0, min(starts[i] + slots[i] - 0.1, s0 + 4.5), sc["on_screen_text"]))
    ass = subtitles.build(scene_words, W, H, kind, workdir / "subs.ass", heads)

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
        if v.get("prepared"):  # framed excerpt, already W x H and D long: untouched picture
            cmd += ["-t", f"{D:.3f}", "-i", v["path"]]
            fl.append(f"[{i}:v]fps={fps},format=yuv420p,setsar=1,trim=duration={D:.3f},setpts=PTS-STARTPTS[v{i}]")
        elif v.get("video"):  # stock b-roll clip: loop if shorter than the scene, cover-crop, slight dim for subtitles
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
    ai = n + 1
    cmd += ["-i", str(mix)]
    host = ""
    if (settings().get("mascot") or {}).get("enabled"):
        try:  # the channel's own animated cartoon host, lip-synced to the narration (never breaks the render)
            size = (settings()["mascot"].get("size_short", 240) if kind == "short" else settings()["mascot"].get("size_long", 250))
            lst = mascot.build(narr, fps, size, workdir)
            mx, my = mascot.position(kind, W, H, size)
            host = f"[hostin]overlay=x={mx}:y='{my}+5*sin(2*PI*t/2.4)':eval=frame:shortest=0:eof_action=pass,"
            mascot_input = ["-f", "concat", "-safe", "0", "-i", str(lst)]
        except Exception as e:  # noqa: BLE001
            log.warning("mascot skipped: %s", e)
            host = ""
    sub = f"subtitles='{_esc(ass)}':fontsdir='{_esc(FONTS_DIR)}'[main]"
    logo_at = len(fl)
    fl.append(f"[{cur}][logo]overlay=x=W-w-36:y={ly}:shortest=1" + (f"[lg];[lg]{host}{sub}" if host else f",{sub}"))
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
    if host:
        hi = n + 2 + (2 if use_bookends else 0)
        cmd += mascot_input
        fl.append(f"[{hi}:v]fps={fps},format=rgba,trim=duration={total:.3f},setpts=PTS-STARTPTS[hostin]")
    audio_map = "[aout]"
    out = workdir / f"final_{kind}.mp4"
    pr, crf = preset()
    enc = ["-map", "[vout]", "-map", audio_map, "-c:v", "libx264", "-preset", pr, "-crf", crf, "-pix_fmt", "yuv420p",
           "-color_range", "tv", "-r", str(fps), "-profile:v", "high", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
           "-movflags", "+faststart", str(out)]
    try:
        _run(cmd + ["-filter_complex", ";".join(fl)] + enc, "final video")
    except RuntimeError as e:
        if not host:
            raise
        # the animated host is an extra: never lose a video over it. Same graph without the host overlay.
        log.warning("final render failed with the host (%s) — rendering without it", str(e)[-300:])
        fl[logo_at] = f"[{cur}][logo]overlay=x=W-w-36:y={ly}:shortest=1,{sub}"
        fl = [x for x in fl if not x.endswith("[hostin]")]
        _run(cmd[:-len(mascot_input)] + ["-filter_complex", ";".join(fl)] + enc, "final video (no host)")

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
                title = (sc.get("chapter") or "").strip()[:60] or names.get(s, s.title())
                chapters.append({"t": 0.0 if not chapters else round(starts[i] + intro_dur, 1), "title": title})
                last = s
    srt = subtitles.to_srt(scene_words, workdir / "captions.srt", offset=intro_dur)
    meta = {"path": str(out), "kind": kind, "expected_duration": total + (intro_dur + _bookend("outro") if use_bookends else 0),
            "chapters": chapters, "captions": str(srt), "visuals": vis, "intro_offset": intro_dur,
            "voice_providers": voice["providers"]}
    (workdir / "render.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def _has_audio(p: Path) -> bool:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0",
                        str(p)], capture_output=True, text=True)
    return bool(r.stdout.strip())


def frame_excerpt(parts: list[tuple[Path, float]], credit: str, W: int, H: int, fps: int, D: float, out: Path) -> Path:
    """Cuts (original picture, no colour change) played back to back inside the rounded card; if they end
    before the scene does (D), the last frame holds."""
    x, y, bw, bh = visuals.excerpt_box(W, H)
    frame = visuals.excerpt_frame(W, H, credit, out.with_suffix(".frame.png"))
    seconds = sum(sec for _, sec in parts)
    hold = max(0.0, D - seconds)
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    fc = []
    for j, (clip, sec) in enumerate(parts):
        cmd += ["-i", str(clip)]
        fc.append(f"[{j}:v]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},setsar=1,fps={fps},"
                  f"format=yuv420p,trim=duration={sec:.3f},setpts=PTS-STARTPTS[p{j}]")
    cmd += ["-loop", "1", "-i", str(frame)]
    fc.append("".join(f"[p{j}]" for j in range(len(parts))) + f"concat=n={len(parts)}:v=1:a=0,"
              f"tpad=stop_mode=clone:stop_duration={hold:.3f},pad={W}:{H}:{x}:{y}:color=0xF4F1EA[c]")
    fc.append(f"[c][{len(parts)}:v]overlay=0:0:format=auto,format=yuv420p[v]")
    _run(cmd + ["-filter_complex", ";".join(fc), "-map", "[v]", "-an", "-t", f"{D:.3f}", "-c:v", "libx264",
                "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", str(out)], "excerpt frame")
    return out


def _bookend(name: str) -> float:
    p = ROOT / "assets" / "brand" / "bookends.json"
    return float(json.loads(p.read_text())[name]) if p.exists() else 0.0
