"""Run ONCE on your own PC to mint a YouTube refresh token with ALL the scopes SCENE KA SACH uses
(upload + manage playlists/thumbnails + read for verification + analytics).
  pip install google-auth-oauthlib
  python workflows/get_refresh_token.py path/to/client_secret.json
Then paste the printed token into GitHub → Settings → Secrets → Actions → YT_REFRESH_TOKEN (replace)."""
import sys
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube",
          "https://www.googleapis.com/auth/youtube.force-ssl",
          "https://www.googleapis.com/auth/yt-analytics.readonly"]
flow = InstalledAppFlow.from_client_secrets_file(sys.argv[1], SCOPES)
creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")
print("\nYT_REFRESH_TOKEN =", creds.refresh_token)
print("(Do not paste this into chats or commit it anywhere.)")
