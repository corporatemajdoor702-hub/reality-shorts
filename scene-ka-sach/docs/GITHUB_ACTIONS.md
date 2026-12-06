# Running SCENE KA SACH fully automatically on GitHub Actions

Workflow: `.github/workflows/scene-ka-sach.yml` (repo root). No PC needs to stay on.

## Schedule (IST)
| When | What | Uploads (quota) |
|---|---|---|
| Sun 05:47 | analytics + weekly report → research (if queue empty) → 1 long + 2 Shorts | long → Tue 19:00, Shorts → Mon 18:30, Wed 18:30 (~5,100 units) |
| Wed 05:47 | 2 queued Shorts from the same topic (independent angles) | Fri 18:30, Sat 12:30 (~3,400 units) |
Manual run: Actions → *SCENE KA SACH autopilot* → Run workflow (`long` or `short`).

## Secrets / variables used
Secrets (already set): `GEMINI_API_KEY`, `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`.
Optional secrets: `ELEVENLABS_API_KEY` (paid plan → ElevenLabs voice), `PEXELS_API_KEY` (stock photos), `YOUTUBE_API_KEY`.
Variables: `SSK_AUTONOMOUS` — **unset = every video uploads PRIVATE for review; `1` = scheduled public releases**
(each video still passes the publishing gate; risky ones are held). `ELEVENLABS_VOICE_ID`, `ELEVENLABS_FREE`.

## Free-tier mode (what your current key supports)
Your Gemini key has no Google-Search-grounding quota, so research runs in **RSS mode** automatically:
real headlines + article URLs from Google News/Bing, articles downloaded, and every claim must carry a quote
that is found verbatim in the article text (unmatched quotes are discarded). Voice = Gemini TTS (voice "Kore"),
batched ~950 characters per request. If you enable billing on the Gemini project later, grounded research is
used automatically (`research.mode: auto`).

## YouTube permissions
The current refresh token is upload-only. Uploads, scheduling and thumbnails work. Playlists, post-upload
verification, comments and analytics need more scopes: run `python workflows/get_refresh_token.py client_secret.json`
on your PC once and replace the `YT_REFRESH_TOKEN` secret.
Public visibility also requires the YouTube API audit for unaudited projects (see README).

## State and outputs
- `ssk-state` branch: SQLite DB (topics, claims, uploads, quota, spend), research dossiers, weekly reports.
- Each run's videos, scripts, metadata, thumbnails and dossiers → run page → Artifacts (kept 14 days).
- Emergency stop: Actions → disable the workflow (or set `SSK_AUTONOMOUS` empty to fall back to private).

## Same channel as reality-shorts?
The existing `reality.yml` bot also posts one Short daily with the same YouTube login and shares the
10,000-unit daily API quota (each upload ≈1,600). Both fit, but decide whether both should post to this channel.

## Instagram Reels (cross-posting Shorts)

Every Short that is scheduled public on YouTube is also posted to Instagram as a Reel, **at the same slot time**
(09:00 and 18:00 IST). Instagram's API cannot schedule posts, so the daily run parks the Short (AES-encrypted)
on the `ig-queue` release, and two extra cron runs (08:50 and 17:50 IST) wait for the exact time and publish it.

Setup (Instagram API with Instagram Login — no Facebook Page needed):
1. Instagram app → Settings → Account type → switch to **Professional (Creator or Business)**.
2. developers.facebook.com → My Apps → Create app → use case **"Manage messaging & content on Instagram"**.
3. In the app: Instagram → **API setup with Instagram login** → "Add account" → log in with the channel's Instagram.
   Grant `instagram_business_basic` and `instagram_business_content_publish`.
4. Click **Generate token** next to the account. Copy it.
5. GitHub → Settings → Secrets and variables → Actions → New repository secret `IG_ACCESS_TOKEN` = that token.
   (`IG_USER_ID` is optional; it is read from the token.)

The token is long-lived (~60 days). `check-setup` shows the account it belongs to; regenerate it before it
expires (step 4) and replace the secret. Instagram has no private posts: nothing is queued unless the YouTube
public gate passed.
