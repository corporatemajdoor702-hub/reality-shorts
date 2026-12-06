"""Upload video.mp4 to YouTube as a PRIVATE video for the owner to review."""
import json
import os
import sys
import urllib.parse
import urllib.request

NAMES = ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")


def access_token(client_id, client_secret, refresh_token):
    data = urllib.parse.urlencode({
        "client_id": client_id, "client_secret": client_secret,
        "refresh_token": refresh_token, "grant_type": "refresh_token"}).encode()
    with urllib.request.urlopen("https://oauth2.googleapis.com/token", data, 60) as r:
        return json.load(r)["access_token"]


def upload(token, title, path="video.mp4"):
    with open(path, "rb") as f:
        video = f.read()
    meta = {
        "snippet": {"title": title.replace("<", "").replace(">", "")[:100],
                    "description": "मेरी निजी राय। AI आवाज़ का इस्तेमाल हुआ है। #Shorts",
                    "categoryId": "24"},
        "status": {"privacyStatus": os.environ.get("PRIVACY", "private") if os.environ.get("PRIVACY") in ("private","unlisted","public") else "private", "selfDeclaredMadeForKids": False,
                   "containsSyntheticMedia": True},
    }
    start = urllib.request.Request(
        "https://www.googleapis.com/upload/youtube/v3/videos"
        "?uploadType=resumable&part=snippet,status",
        data=json.dumps(meta).encode(),
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json; charset=UTF-8",
                 "X-Upload-Content-Type": "video/mp4",
                 "X-Upload-Content-Length": str(len(video))})
    with urllib.request.urlopen(start, timeout=60) as r:
        location = r.headers["Location"]
    send = urllib.request.Request(location, data=video, method="PUT",
                                  headers={"Content-Type": "video/mp4"})
    with urllib.request.urlopen(send, timeout=600) as r:
        return json.load(r)["id"]


def main():
    values = [os.environ.get(n, "").strip() for n in NAMES]
    if not all(values):
        print("YouTube secrets not set yet; skipping upload")
        return
    title = os.environ.get("TOPIC", "").strip()
    if not title:
        sys.exit("TOPIC is missing")
    print("Uploaded, video id:", upload(access_token(*values), title))


if __name__ == "__main__":
    main()
