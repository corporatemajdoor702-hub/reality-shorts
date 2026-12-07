"""Keep finished-but-unpublished videos between CI runs.

Rendered files only live for one GitHub Actions run. If uploading fails (YouTube's daily quota, an API outage),
park() encrypts the video's work folder (final video, thumbnails, metadata, captions, render.json) and parks it
on the GitHub release "carry-queue"; the next run's restore() brings it back, so the work and API spend aren't lost.
"""
from __future__ import annotations
import tarfile
import tempfile
from pathlib import Path
from core import control
from core.log import get
from database import db
from publishing.instagram import _gh, _openssl

log = get("carry")
RELEASE = "carry-queue"
SKIP = {"visuals", "audio", "excerpts", "narration.wav", "mix.wav"}


def _key(vid: int) -> str:
    return f"carry:{vid}"


def park() -> list[int]:
    """Park every ready, not-yet-uploaded video whose files exist. Also drops parked copies no longer needed."""
    parked = []
    for r in db.q("SELECT key, value FROM control WHERE key LIKE 'carry:%' AND value != ''"):
        v = db.one("SELECT youtube_id, stage FROM videos WHERE id=?", (int(r["key"].split(":")[1]),))
        if not v or v["youtube_id"] or v["stage"] in ("expired", "failed", "duplicate"):
            _gh("release", "delete-asset", RELEASE, r["value"], "--yes", check=False)
            control.set(r["key"], "")
    for v in db.q("SELECT id, workdir, video_path FROM videos WHERE stage='ready' AND youtube_id IS NULL"):
        if control.get(_key(v["id"])) or not v["video_path"] or not Path(v["video_path"]).exists():
            continue
        wd = Path(v["workdir"])
        asset = f"carry_{v['id']}.tar.enc"
        try:
            with tempfile.TemporaryDirectory() as td:
                tar = Path(td) / "v.tar"
                with tarfile.open(tar, "w") as t:
                    for p in wd.iterdir():
                        if p.name not in SKIP:
                            t.add(p, arcname=p.name)
                _openssl(["-salt"], tar, Path(td) / asset)
                if _gh("release", "view", RELEASE, check=False).returncode != 0:
                    _gh("release", "create", RELEASE, "--prerelease", "--title", "Unpublished videos (encrypted, managed by CI)",
                        "--notes", "Finished videos waiting for an upload slot. Assets are deleted once uploaded.")
                _gh("release", "upload", RELEASE, str(Path(td) / asset), "--clobber")
            control.set(_key(v["id"]), asset)
            parked.append(v["id"])
        except Exception as e:  # noqa: BLE001
            log.warning("could not park video %s: %s", v["id"], e)
    return parked


def restore() -> list[int]:
    """Bring parked videos back into their work folders (before publishing)."""
    got = []
    for r in db.q("SELECT key, value FROM control WHERE key LIKE 'carry:%' AND value != ''"):
        vid = int(r["key"].split(":")[1])
        v = db.one("SELECT workdir, video_path, youtube_id FROM videos WHERE id=?", (vid,))
        if not v or v["youtube_id"] or (v["video_path"] and Path(v["video_path"]).exists()):
            continue
        try:
            with tempfile.TemporaryDirectory() as td:
                _gh("release", "download", RELEASE, "-p", r["value"], "-D", td, "--clobber")
                tar = Path(td) / "v.tar"
                _openssl(["-d"], Path(td) / r["value"], tar)
                wd = Path(v["workdir"])
                wd.mkdir(parents=True, exist_ok=True)
                with tarfile.open(tar) as t:
                    t.extractall(wd, filter="data")
            got.append(vid)
        except Exception as e:  # noqa: BLE001
            log.warning("could not restore video %s: %s", vid, e)
    return got
