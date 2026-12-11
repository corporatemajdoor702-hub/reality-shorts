"""YouTube Data API v3 + Analytics API client.

OAuth: desktop "installed app" flow. First run opens a browser on YOUR PC to authorise the channel;
the refresh token is stored in YOUTUBE_TOKEN_FILE (git-ignored).

Quota: default 10,000 units/day (resets midnight Pacific). We track usage per Pacific day and refuse
calls that would cross (limit - reserve).
"""
from __future__ import annotations
import hashlib
import json
import random
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from core import control
from core.config import ROOT, env, settings
from core.log import get
from database import db

log = get("youtube")
SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube",
          "https://www.googleapis.com/auth/youtube.force-ssl",
          "https://www.googleapis.com/auth/yt-analytics.readonly",
          "https://www.googleapis.com/auth/drive.file"]  # only files this app creates (DB backups)
COST = {"videos.insert": 1600, "videos.list": 1, "videos.update": 50, "thumbnails.set": 50, "playlists.list": 1,
        "playlists.insert": 50, "playlistItems.insert": 50, "captions.insert": 400, "commentThreads.insert": 50,
        "channels.list": 1, "search.list": 100}
RETRIABLE = {500, 502, 503, 504}


class QuotaExceeded(RuntimeError):
    pass


def pacific_day() -> str:
    return datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%d")


def quota_used() -> int:
    r = db.one("SELECT units FROM quota WHERE day=? AND api='youtube_data'", (pacific_day(),))
    return r["units"] if r else 0


def spend_quota(op: str) -> None:
    p = settings()["publishing"]
    units = COST.get(op, 1)
    limit = p["daily_quota_units"] - (p["quota_reserve"] if op == "videos.insert" else 0)  # keep reserve for follow-up calls
    if quota_used() + units > limit:
        raise QuotaExceeded(f"{op} needs {units} units; used {quota_used()} of {p['daily_quota_units']} today")
    db.ex("INSERT INTO quota(day,api,units) VALUES(?,?,?) ON CONFLICT(day,api) DO UPDATE SET units=units+?",
          (pacific_day(), "youtube_data", units, units))


def credentials(interactive: bool = False):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    if env("YT_REFRESH_TOKEN"):  # CI / GitHub Actions secrets
        creds = Credentials(None, refresh_token=env("YT_REFRESH_TOKEN"), client_id=env("YT_CLIENT_ID"),
                            client_secret=env("YT_CLIENT_SECRET"), token_uri="https://oauth2.googleapis.com/token")
        creds.refresh(Request())
        return creds
    tok = ROOT / (env("YOUTUBE_TOKEN_FILE") or "config/youtube_token.json")
    creds = Credentials.from_authorized_user_file(str(tok), SCOPES) if tok.exists() else None
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        tok.write_text(creds.to_json())
    if not creds or not creds.valid:
        if not interactive:
            raise RuntimeError("YouTube not authorised. Run:  python cli.py youtube-auth")
        from google_auth_oauthlib.flow import InstalledAppFlow
        secrets = ROOT / (env("YOUTUBE_CLIENT_SECRETS") or "config/client_secret.json")
        if not secrets.exists():
            raise RuntimeError(f"OAuth client file missing: {secrets} (see README → YouTube setup)")
        flow = InstalledAppFlow.from_client_secrets_file(str(secrets), SCOPES)
        creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")
        tok.write_text(creds.to_json())
    return creds


def service(name: str = "youtube", version: str = "v3"):
    from googleapiclient.discovery import build
    return build(name, version, credentials=credentials(), cache_discovery=False)


def call(op: str, request, retries: int = 6):
    from googleapiclient.errors import HttpError
    spend_quota(op)
    for attempt in range(retries):
        try:
            return request.execute()
        except HttpError as e:
            if e.resp.status in RETRIABLE and attempt < retries - 1:
                time.sleep(min(60, 2 ** attempt + random.random()))
                continue
            if e.resp.status == 403 and b"quotaExceeded" in e.content:
                raise QuotaExceeded(str(e))
            raise
        except (ConnectionError, TimeoutError, OSError):
            if attempt < retries - 1:
                time.sleep(min(60, 2 ** attempt + random.random()))
                continue
            raise


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def channel_info() -> dict:
    yt = service()
    r = call("channels.list", yt.channels().list(part="snippet,statistics,status,brandingSettings", mine=True))
    return (r.get("items") or [{}])[0]


def handle_available(handle: str) -> bool | None:
    """True if no channel uses the handle (API key only). None if we can't check."""
    from core.http import request
    key = env("YOUTUBE_API_KEY")
    if not key:
        return None
    r = request("GET", "https://www.googleapis.com/youtube/v3/channels",
                params={"part": "id", "forHandle": handle.lstrip("@"), "key": key})
    if not r.ok:
        return None
    return not r.json().get("items")


def ensure_playlist(yt, title: str) -> str:
    r = db.one("SELECT value FROM control WHERE key=?", (f"playlist:{title}",))
    if r:
        return r["value"]
    page = None
    while True:
        res = call("playlists.list", yt.playlists().list(part="snippet", mine=True, maxResults=50, pageToken=page))
        for p in res.get("items", []):
            if p["snippet"]["title"] == title:
                control.set(f"playlist:{title}", p["id"])
                return p["id"]
        page = res.get("nextPageToken")
        if not page:
            break
    res = call("playlists.insert", yt.playlists().insert(part="snippet,status", body={
        "snippet": {"title": title, "description": "SCENE KA SACH — Fame ke peeche ki story. Receipts ke saath.",
                    "defaultLanguage": "hi"}, "status": {"privacyStatus": "public"}}))
    control.set(f"playlist:{title}", res["id"])
    return res["id"]


def upload(video_id: int, publish_at_utc: str | None = None, privacy: str = "private") -> str:
    """Upload a produced video. publish_at_utc (RFC3339) schedules a public release (video stays private until then)."""
    from googleapiclient.http import MediaFileUpload
    control.check("upload")
    v = db.one("SELECT * FROM videos WHERE id=?", (video_id,))
    if v["youtube_id"]:
        log.info("video %s already uploaded as %s — skipping", video_id, v["youtube_id"])
        return v["youtube_id"]
    h = v["content_hash"] or sha256(v["video_path"])
    dup = db.one("SELECT id, youtube_id FROM videos WHERE content_hash=? AND youtube_id IS NOT NULL AND id!=?", (h, video_id))
    if dup:
        raise RuntimeError(f"duplicate content: identical file already uploaded as {dup['youtube_id']}")
    meta = json.loads(Path(v["metadata_path"]).read_text(encoding="utf-8"))
    if meta.get("pinned_comment"):   # video files are gone by the time it goes public: keep the comment
        control.set(f"comment:{video_id}", meta["pinned_comment"])
    p = settings()["publishing"]
    status = {"privacyStatus": "private" if publish_at_utc else privacy, "selfDeclaredMadeForKids": p["made_for_kids"],
              "embeddable": True, "license": "youtube", "containsSyntheticMedia": p["contains_synthetic_media"]}
    if publish_at_utc:
        status["publishAt"] = publish_at_utc
    body = {"snippet": {"title": meta["upload_title"][:100], "description": meta["description"], "tags": meta["tags"],
                        "categoryId": p["category_id"], "defaultLanguage": p["default_language"],
                        "defaultAudioLanguage": p["default_language"]}, "status": status}
    yt = service()
    spend_quota("videos.insert")
    req = yt.videos().insert(part="snippet,status", body=body,
                             media_body=MediaFileUpload(v["video_path"], chunksize=8 * 1024 * 1024, resumable=True,
                                                        mimetype="video/mp4"))
    from googleapiclient.errors import HttpError
    resp, tries = None, 0
    while resp is None:
        try:
            _, resp = req.next_chunk()
        except HttpError as e:
            if e.resp.status in RETRIABLE and tries < 8:
                tries += 1
                time.sleep(min(64, 2 ** tries))
                continue
            db.ex("INSERT INTO uploads(video_id,action,ok,detail) VALUES(?,?,0,?)", (video_id, "videos.insert", str(e)[:1000]))
            raise
        except (ConnectionError, TimeoutError, OSError):
            if tries < 8:
                tries += 1
                time.sleep(min(64, 2 ** tries))
                continue
            raise
    yid = resp["id"]
    db.ex("UPDATE videos SET youtube_id=?, content_hash=?, privacy=?, publish_at=?, playlist=?, stage='uploaded', "
          "updated_at=CURRENT_TIMESTAMP WHERE id=?", (yid, h, status["privacyStatus"], publish_at_utc, meta["playlist"], video_id))
    db.ex("INSERT INTO uploads(video_id,youtube_id,action,ok,detail) VALUES(?,?,?,1,?)", (video_id, yid, "videos.insert", meta["upload_title"]))
    # thumbnail (needs a verified channel), playlist, captions — failures are logged, not fatal
    for label, fn in (("thumbnails.set", lambda: _thumb(yt, yid, v["thumbnail_path"])),
                      ("playlistItems.insert", lambda: _playlist(yt, yid, meta["playlist"])),
                      ("captions.insert", lambda: _captions(yt, yid, v["workdir"]) if settings()["publishing"].get("upload_captions") else None)):
        try:
            fn()
            db.ex("INSERT INTO uploads(video_id,youtube_id,action,ok) VALUES(?,?,?,1)", (video_id, yid, label))
        except Exception as e:
            log.warning("%s failed for %s: %s", label, yid, e)
            db.ex("INSERT INTO uploads(video_id,youtube_id,action,ok,detail) VALUES(?,?,?,0,?)", (video_id, yid, label, str(e)[:1000]))
    try:
        verify(video_id)
    except Exception as e:  # e.g. token has upload-only scope: videos.list -> 403
        db.ex("INSERT INTO uploads(video_id,youtube_id,action,ok,detail) VALUES(?,?,?,?,?)",
              (video_id, yid, "verify", 0, f"skipped: {str(e)[:300]} (re-authorise with full scopes to enable)"))
    return yid


def _thumb(yt, yid, path):
    from googleapiclient.http import MediaFileUpload
    if path:
        call("thumbnails.set", yt.thumbnails().set(videoId=yid, media_body=MediaFileUpload(path, mimetype="image/jpeg")))


def _playlist(yt, yid, title):
    pid = ensure_playlist(yt, title)
    call("playlistItems.insert", yt.playlistItems().insert(part="snippet", body={
        "snippet": {"playlistId": pid, "resourceId": {"kind": "youtube#video", "videoId": yid}}}))


def _captions(yt, yid, workdir):
    from googleapiclient.http import MediaFileUpload
    srt = Path(workdir) / "captions.srt"
    if srt.exists():
        call("captions.insert", yt.captions().insert(part="snippet", body={
            "snippet": {"videoId": yid, "language": "hi", "name": "Hinglish", "isDraft": False}},
            media_body=MediaFileUpload(str(srt), mimetype="application/octet-stream")))


def verify(video_id: int) -> dict:
    v = db.one("SELECT * FROM videos WHERE id=?", (video_id,))
    meta = json.loads(Path(v["metadata_path"]).read_text(encoding="utf-8"))
    yt = service()
    r = call("videos.list", yt.videos().list(part="snippet,status,processingDetails", id=v["youtube_id"]))
    items = r.get("items", [])
    problems = []
    if not items:
        problems.append("video not found after upload")
    else:
        it = items[0]
        if it["snippet"]["title"] != meta["upload_title"][:100]:
            problems.append("title mismatch")
        if v["publish_at"] and not it["status"].get("publishAt"):
            problems.append("publishAt not set")
        if it["status"].get("uploadStatus") in ("failed", "rejected"):
            problems.append(f"upload status {it['status'].get('uploadStatus')}: {it['status'].get('rejectionReason') or it['status'].get('failureReason')}")
    ok = not problems
    db.ex("INSERT INTO uploads(video_id,youtube_id,action,ok,detail) VALUES(?,?,?,?,?)",
          (video_id, v["youtube_id"], "verify", int(ok), "; ".join(problems) or "metadata verified"))
    if not ok:
        db.event("error", "youtube", f"verify failed for video {video_id}: {problems}")
    return {"ok": ok, "problems": problems}


def post_comment(video_id: int) -> bool:
    """Post the prepared comment once the video is public. (The API cannot pin comments — pin it in Studio.)"""
    v = db.one("SELECT * FROM videos WHERE id=?", (video_id,))
    mp = Path(v["metadata_path"] or "")
    text = (json.loads(mp.read_text(encoding="utf-8")).get("pinned_comment") if mp.is_file()
            else control.get(f"comment:{video_id}")) or ""
    if v["kind"] == "short":   # send Short viewers to the full story (long videos get almost no traffic otherwise)
        t = db.one("SELECT id, parent_topic_id FROM topics WHERE id=?", (v["topic_id"],))
        root = t["parent_topic_id"] or t["id"]
        lv = db.one("SELECT youtube_id FROM videos WHERE topic_id=? AND kind='long' AND youtube_id IS NOT NULL "
                    "AND publish_at <= strftime('%Y-%m-%dT%H:%M:%SZ','now')", (root,))
        if lv:
            text = f"🎬 Poori story (full video): https://youtu.be/{lv['youtube_id']}\n\n{text}".strip()
    if not text:
        return False   # nothing prepared (older video whose files are gone): nothing to post
    yt = service()
    ch = channel_info()
    call("commentThreads.insert", yt.commentThreads().insert(part="snippet", body={"snippet": {
        "channelId": ch["id"], "videoId": v["youtube_id"],
        "topLevelComment": {"snippet": {"textOriginal": text}}}}))
    return True
