"""Instagram Reels: post each YouTube Short to Instagram at the same release time.

Instagram's API cannot schedule posts, and a media container expires after 24 h. So:
  1. queue()    (daily production run): the Short is encrypted and parked as an asset on a GitHub
                 release ("ig-queue"; the repo is public, so the file is AES-encrypted with a key derived
                 from a secret), and a row goes into ig_queue with the YouTube publish time.
  2. post_due() (runs at 08:55 / 17:55 IST): waits until the slot time, decrypts, uploads to Instagram
                 (resumable upload), waits for processing, publishes, then deletes the parked asset.

Uses "Instagram API with Instagram Login" (graph.instagram.com): only IG_ACCESS_TOKEN is required
(instagram_business_basic + instagram_business_content_publish). IG_USER_ID is optional (read from /me).
Instagram has no private posts, so nothing is queued unless the public YouTube gate passed.
"""
from __future__ import annotations
import hashlib
import json
import os
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from core import control
from core.config import env, settings
from core.http import request
from core.log import get
from database import db

log = get("instagram")
RELEASE = "ig-queue"


def _cfg() -> dict:
    return settings().get("instagram", {})


def enabled() -> bool:
    return bool(env("IG_ACCESS_TOKEN")) and _cfg().get("enabled", True)


def _facebook_token() -> bool:
    """Instagram-Login tokens start with 'IG'; Facebook-Login / Unified-login tokens start with 'EAA'."""
    return _token().startswith("EAA")


def _base() -> str:
    host = "graph.facebook.com" if _facebook_token() else "graph.instagram.com"
    return f"https://{host}/{_cfg().get('graph_version', 'v23.0')}"


def _token() -> str:
    return env("IG_ACCESS_TOKEN")


def account() -> dict:
    """{user_id, username} of the Instagram professional account this token can publish to."""
    if _facebook_token():
        if env("IG_USER_ID"):
            r = request("GET", f"{_base()}/{env('IG_USER_ID')}", params={"fields": "id,username", "access_token": _token()}, retries=1)
            if r.ok:
                return {"user_id": r.json()["id"], "username": r.json().get("username")}
        r = request("GET", f"{_base()}/me/accounts", retries=1,
                    params={"fields": "name,instagram_business_account{id,username}", "access_token": _token()})
        if not r.ok:
            raise RuntimeError(f"Instagram token check failed: HTTP {r.status_code} {r.text[:200]}")
        for page in r.json().get("data", []):
            ig = page.get("instagram_business_account")
            if ig:
                return {"user_id": ig["id"], "username": ig.get("username"), "page": page.get("name")}
        raise RuntimeError("token works but no Instagram professional account is linked to any of its Facebook Pages")
    r = request("GET", f"{_base()}/me", params={"fields": "user_id,username", "access_token": _token()}, retries=1)
    if not r.ok:
        raise RuntimeError(f"Instagram token check failed: HTTP {r.status_code} {r.text[:200]}")
    return r.json()


def _user_id() -> str:
    return env("IG_USER_ID") or str(account()["user_id"])


def _key() -> str:
    # stable secret-derived key; YT_CLIENT_SECRET does not rotate like access tokens do
    base = env("SSK_QUEUE_KEY") or env("YT_CLIENT_SECRET") or ""
    if not base:
        raise RuntimeError("no secret available to encrypt queued Reels (set SSK_QUEUE_KEY)")
    return hashlib.sha256(("ssk-ig-queue:" + base).encode()).hexdigest()


def _openssl(args: list[str], src: Path, dst: Path) -> None:
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", *args, "-pass", "env:SSK_ENC_KEY",
                    "-in", str(src), "-out", str(dst)], check=True, env={**os.environ, "SSK_ENC_KEY": _key()})


def _gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], check=check, capture_output=True, text=True)


def caption(meta: dict) -> str:
    """Reel caption: hook + body + hashtags + AI disclosure, within Instagram's 2,200 chars / 30 hashtags."""
    from publishing.seo import DISCLOSURE
    tags = [t for t in meta.get("hashtags", []) if t.lower() != "#shorts"]
    tags += [f"#{t}" for t in _cfg().get("extra_hashtags", ["SceneKaSach", "Bollywood", "RealityTV"])
             if f"#{t}".lower() not in {x.lower() for x in tags}]
    first = meta.get("description", "").split("\n\n📚")[0].strip()
    clips = [ln.strip("• ").split(" — ")[0] for ln in meta.get("description", "").splitlines() if "Clip:" in ln]
    parts = [meta.get("recommended_title", "").strip(), "", first, "",
             "📚 Sources: link in YouTube description (SCENE KA SACH)"]
    if clips:
        parts += ["🎞️ " + " · ".join(dict.fromkeys(clips))]
    parts += ["", DISCLOSURE, "", " ".join(tags[:30])]
    text = "\n".join(parts).strip()
    return text[:2190]


def queue(video_id: int, publish_at_utc: str) -> dict:
    """Park a scheduled Short for Instagram. Never raises into the YouTube flow (caller wraps it)."""
    if not enabled():
        return {"skipped": "IG_ACCESS_TOKEN not set"}
    v = db.one("SELECT * FROM videos WHERE id=?", (video_id,))
    if v["kind"] != "short":
        return {"skipped": "only Shorts go to Instagram"}
    if db.one("SELECT 1 FROM ig_queue WHERE video_id=?", (video_id,)):
        return {"skipped": "already queued"}
    meta = json.loads(Path(v["metadata_path"]).read_text(encoding="utf-8"))
    asset = f"reel_{video_id}.mp4.enc"
    with tempfile.TemporaryDirectory() as td:
        enc = Path(td) / asset
        _openssl(["-salt"], Path(v["video_path"]), enc)
        if _gh("release", "view", RELEASE, check=False).returncode != 0:
            _gh("release", "create", RELEASE, "--prerelease", "--title", "Instagram queue (encrypted, managed by CI)",
                "--notes", "Encrypted Reels waiting for their release slot. Assets are deleted after posting.")
        _gh("release", "upload", RELEASE, str(enc), "--clobber")
    db.ex("INSERT INTO ig_queue(video_id,publish_at,asset,caption,status) VALUES(?,?,?,?,'queued')",
          (video_id, publish_at_utc, asset, caption(meta)))
    log.info("reel for video %s queued for %s", video_id, publish_at_utc)
    return {"queued": video_id, "publish_at": publish_at_utc}


def _utc(iso: str) -> datetime:
    return datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _publish(path: Path, text: str) -> str:
    base, tok, uid = _base(), _token(), _user_id()
    r = request("POST", f"{base}/{uid}/media", retries=1, data={
        "media_type": "REELS", "upload_type": "resumable", "caption": text, "share_to_feed": "true",
        "access_token": tok})
    if not r.ok:
        raise RuntimeError(f"create container: HTTP {r.status_code} {r.text[:300]}")
    j = r.json()
    cid, uri = j["id"], j.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{_cfg().get('graph_version', 'v23.0')}/{j['id']}"
    data = path.read_bytes()
    up = request("POST", uri, retries=1, timeout=600, data=data,
                 headers={"Authorization": f"OAuth {tok}", "offset": "0", "file_size": str(len(data))})
    if not up.ok:
        raise RuntimeError(f"upload: HTTP {up.status_code} {up.text[:300]}")
    for _ in range(60):  # Instagram transcodes the Reel; usually < 2 min
        s = request("GET", f"{base}/{cid}", retries=1, params={"fields": "status_code,status", "access_token": tok}).json()
        if s.get("status_code") == "FINISHED":
            break
        if s.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"processing failed: {s}")
        time.sleep(10)
    else:
        raise RuntimeError("processing timed out")
    p = request("POST", f"{base}/{uid}/media_publish", retries=1, data={"creation_id": cid, "access_token": tok})
    if not p.ok:
        raise RuntimeError(f"publish: HTTP {p.status_code} {p.text[:300]}")
    return p.json()["id"]


def post_due(max_wait_minutes: int = 20) -> list[dict]:
    """Post every queued Reel whose slot is within max_wait_minutes (sleeping until the exact time)."""
    control.check("instagram")
    if not enabled():
        return [{"skipped": "IG_ACCESS_TOKEN not set"}]
    now = datetime.now(timezone.utc)
    rows = [r for r in db.q("SELECT * FROM ig_queue WHERE status='queued' ORDER BY publish_at")
            if (_utc(r["publish_at"]) - now).total_seconds() <= max_wait_minutes * 60]
    out = []
    for r in rows:
        wait = (_utc(r["publish_at"]) - datetime.now(timezone.utc)).total_seconds()
        if wait > 0:
            log.info("waiting %.0f s for the %s slot", wait, r["publish_at"])
            time.sleep(wait)
        if (datetime.now(timezone.utc) - _utc(r["publish_at"])).total_seconds() > 6 * 3600:
            db.ex("UPDATE ig_queue SET status='failed', error=COALESCE(error,'')||' | missed slot by >6h' WHERE id=?", (r["id"],))
            db.event("warn", "instagram", f"reel for video {r['video_id']} missed its slot by >6h — not posted")
            continue
        v = db.one("SELECT stage, youtube_id FROM videos WHERE id=?", (r["video_id"],))
        if not v or not v["youtube_id"]:
            db.ex("UPDATE ig_queue SET status='cancelled', error='YouTube upload missing' WHERE id=?", (r["id"],))
            continue
        try:
            with tempfile.TemporaryDirectory() as td:
                _gh("release", "download", RELEASE, "-p", r["asset"], "-D", td, "--clobber")
                mp4 = Path(td) / "reel.mp4"
                _openssl(["-d"], Path(td) / r["asset"], mp4)
                mid = _publish(mp4, r["caption"])
            db.ex("UPDATE ig_queue SET status='posted', ig_media_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", (mid, r["id"]))
            _gh("release", "delete-asset", RELEASE, r["asset"], "--yes", check=False)
            db.event("info", "instagram", f"reel posted for video {r['video_id']}: {mid}")
            out.append({"video": r["video_id"], "instagram_media_id": mid})
        except Exception as e:
            n = (r["attempts"] or 0) + 1
            status = "failed" if n >= 3 else "queued"
            db.ex("UPDATE ig_queue SET attempts=?, status=?, error=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                  (n, status, str(e)[:1000], r["id"]))
            db.event("error", "instagram", f"reel for video {r['video_id']} failed (attempt {n}): {e}")
            out.append({"video": r["video_id"], "error": str(e)[:300]})
    return out
