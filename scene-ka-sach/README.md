# SCENE KA SACH — autonomous Hinglish YouTube studio

*Fame ke peeche ki story. Receipts ke saath.*

Research → fact-check → Hinglish script → ElevenLabs voice → FFmpeg edit → thumbnails → SEO → gated YouTube
scheduling → analytics feedback. One SQLite database, one Python codebase, a local dashboard, and n8n (or the
built-in daemon) as the clock.

```
 research_agent ─► factcheck (dossier + verdict) ─► script_agent (Hinglish, QC loop)
        ▲                                                   │
 analytics/insights ◄─ analytics.collector                  ▼
        ▲                                         voiceovers.tts (ElevenLabs, timestamps)
        │                                                   ▼
 YouTube ◄─ publishing.youtube ◄─ publishing.gate ◄─ thumbnails + publishing.seo ◄─ production.renderer + qc
                                    (holds risky content)
```

## What's in the box
| Module | What it does |
|---|---|
| `agents/research_agent.py` | 20 ideas per cycle from news RSS + India trending + Gemini w/ Google Search grounding; weighted scoring; dedupe |
| `agents/factcheck.py` | Claim-level dossier (claim, URL, publisher, date, evidence, status). **Code** — not the LLM — decides confirmed / allegation_reported / unverified; topic verdict ready/hold/reject; markdown dossier in `research/dossiers/` |
| `agents/script_agent.py` | Long (8–12 min, 11-part) and Short (40–60 s) Hinglish scripts with scene, visual, on-screen text, music mood, SFX; validator rejects unverified claims, unattributed allegations, banned clichés, repeated openings, slideshow-like visuals — and asks the model to revise |
| `voiceovers/tts.py` | ElevenLabs `with-timestamps` per scene (word-accurate subtitles), separate long/short voice settings, pronunciation dictionary, request stitching, cache (never pay twice) |
| `production/visuals.py` | Original motion-graphic cards (title, timeline, quote, stat, map, split, text reveal), licensed photos from Wikimedia Commons / Pexels with licence + attribution tracked per asset |
| `production/renderer.py` | FFmpeg: camera moves, crossfades/dip-to-black by chapter, karaoke ASS subtitles, original synthesised music beds per mood, SFX, side-chain ducking, −14 LUFS, intro/outro bookends |
| `production/qc.py` | Resolution, codec, duration, full decode, loudness, black frames, dead air |
| `thumbnails/generator.py` | 3 concepts (Hero / Receipt / Type), heuristic scoring at mobile size, best pick |
| `publishing/seo.py` | 3 titles + recommended, accuracy checks, description with chapters, sources, image credits, AI disclosure; tags ≤500 chars, hashtags, pinned comment, playlist |
| `publishing/youtube.py` | OAuth, resumable upload with retries, `publishAt` scheduling, thumbnails, playlists, captions, verification, quota ledger, duplicate prevention (DB + SHA-256) |
| `publishing/gate.py` | Holds anything with: unverified/thin research, high sensitivity, privacy flags, unknown licences, QC failure, test voice/mock content, or autonomy off |
| `analytics/collector.py` | Views, watch time, AVD/%, subs, impressions/CTR (where the API returns them), retention curve drop-offs, traffic sources; weekly report; category weights fed back into research |
| `dashboard/` | Control room: pipeline status, schedule, URLs, spend, quota, performance, pause/resume, **emergency stop**, approvals, autonomy switch |
| `workflows/` | `pipeline.py` orchestration, `jobs.py`, `n8n_autopilot.json` (tested import into n8n 2.50), built-in `daemon` alternative |

## Setup on your Windows PC

1. **Install**: Python 3.11+ (tick "Add to PATH"), FFmpeg (`winget install Gyan.FFmpeg`), Git, and optionally Node 24 + n8n (`npm i -g n8n`).
2. **Project**:
   ```powershell
   cd SCENE-KA-SACH
   python -m venv .venv; .\.venv\Scripts\activate
   pip install -r requirements.txt
   copy .env.example .env      # then fill it in (below)
   python cli.py brand         # regenerates logo/banner/intro/outro
   python -m pytest            # unit tests
   python -m pytest -m e2e     # full offline pipeline test (needs espeak-ng for the test voice: winget install espeak-ng)
   ```
3. **Keys** (`.env`):
   - **Claude (optional, recommended)**: platform.claude.com → API keys → `ANTHROPIC_API_KEY` (paid, prepaid credits). When set, Claude Opus 5.5 writes research, dossiers, scripts and SEO; Gemini stays for voice (TTS). Approve a monthly cap in `config/budget.yaml` (`claude:`), it starts at 0.
   - **Gemini**: https://aistudio.google.com/apikey → `GEMINI_API_KEY`. Enable billing on the Google Cloud project to
     use grounding beyond the free tier; budget caps in `config/budget.yaml` stop spend.
   - **ElevenLabs**: https://elevenlabs.io → Profile → API key → `ELEVENLABS_API_KEY`. In *Voice Library* pick an
     Indian Hindi/Hinglish narrator voice (licensed library voice, **not** a clone of any real person), add it to
     "My voices", copy its ID → `ELEVENLABS_VOICE_ID`. Plan: ~50k chars/month needed for 4 long + 16 Shorts → the
     *Creator* tier (100k chars) fits; set `elevenlabs_plan_chars` to your plan.
   - **Pexels** (free, optional): https://www.pexels.com/api → `PEXELS_API_KEY`.
   - **YouTube**: Google Cloud Console → new project → enable *YouTube Data API v3*, *YouTube Analytics API*,
     *Google Drive API* (optional backups) → OAuth consent screen (External, add yourself as test user) →
     Credentials → *OAuth client ID → Desktop app* → download JSON to `config/client_secret.json`.
     Also create an *API key* → `YOUTUBE_API_KEY` (handle checks, trending, reference analysis).
     Then: `python cli.py youtube-auth` (browser opens; choose the SCENE KA SACH channel).
   - Dashboard: set `DASHBOARD_PASSWORD` and `DASHBOARD_SECRET` to long random strings.
4. **Verify**: `python cli.py check-setup` → every line should say OK.
5. **YouTube channel prerequisites**
   - Phone-verify the channel (needed for custom thumbnails and scheduled publishing).
   - ⚠️ **API audit**: videos uploaded through an *unaudited* API project created after July 2020 are locked to
     **private**. Before autonomous public publishing, submit the *YouTube API Services – Audit and Quota Extension*
     form for your project. Until approved, keep using `publish --private-test` and publish manually from Studio.
   - Upload `assets/brand/banner_2560x1440.png`, `profile_800.png`, `watermark_150.png`; paste the description and
     keywords from `docs/CHANNEL_IDENTITY.md`.

## Running it
```powershell
python cli.py dashboard                 # http://127.0.0.1:8765
python cli.py research                  # 20 topics → scored → top picks selected
python cli.py produce                   # next selected topic → dossier → long + 2 Shorts → ready/held
python cli.py publish --private-test    # FIRST TEST: upload as private, review on YouTube
python cli.py daemon                    # or import workflows/n8n_autopilot.json into n8n
```
n8n: Workflows → Import from file → `workflows/n8n_autopilot.json` → create an *HTTP Basic Auth* credential named
"SCENE KA SACH dashboard" with your dashboard user/password → Activate. Keep `python cli.py dashboard` running
(it is the API n8n calls). Workflow timezone is Asia/Kolkata.

## Turning on autonomous publishing (Phase N) — deliberately three locks
1. Review the private test upload(s) → dashboard → **Mark first private test passed** (type `REVIEWED`).
2. Dashboard → **Enable autonomous publishing** (type `PUBLISH`).
3. `config/settings.yaml` → `publishing.autonomous: true`.
From then on `publish_due` schedules every video that passes the gate into the IST calendar
(Mon/Wed/Fri/Sat Short 18:30/12:30, Tue long 19:00). Held videos wait in the dashboard with reasons;
**Approve** overrides only the sensitivity/autonomy holds — never QC, licence or research failures.
**Emergency stop** halts all jobs immediately.

## Budget (₹/month, estimate — verify current prices)
| Item | Estimate |
|---|---|
| ElevenLabs Creator plan | ~₹1,900 |
| Gemini 2.5 Flash (research w/ grounding, dossiers, scripts, SEO) | ~₹300–900 |
| Pexels, Wikimedia Commons, YouTube APIs, FFmpeg, n8n self-hosted | ₹0 |
| **Total** | **~₹2,200–2,800** (hard cap ₹4,500 metered in `config/budget.yaml`) |
Image generation is **off** (cap ₹0) until you approve it.

## Safety rules baked into code
Never-invented facts (claims need sources; sensitive facts need 2 independent reputable domains; Wikipedia is
context only); allegations must be attributed in narration; titles can't use crime/relationship words the
verified claims don't support; private individuals/minors/health → hold; unknown-licence assets → hold;
synthetic-media flag + description disclosure on every upload; no voice cloning of real people.

## Files
`config/` settings, schedule, budget, playlists, pronunciations · `database/` schema + SQLite ·
`research/dossiers/` fact-check docs · `output/topic_XXXX/{long,short}/` script.json/.md, audio, visuals,
final mp4, captions.srt, metadata.json, thumbnails · `analytics/reports/` · `logs/ssk.log` · `backups/`
