# Monetising SCENE KA SACH

The pipeline can make and schedule videos by itself. **Joining the YouTube Partner Program (YPP) is done by
the channel owner in YouTube Studio.** No API can apply for it, and nothing in this repo pretends to.
Check the current thresholds in YouTube Studio → Earn: YouTube changes them, and the numbers below are from
memory, not checked today.

## 1. Eligibility (YouTube Studio → Earn)

| Tier | What you need (check Studio for current numbers) | What it unlocks |
|---|---|---|
| Early tier | ~500 subscribers + 3 public uploads in 90 days + (3,000 long-form watch hours in 12 months **or** 3M Shorts views in 90 days) | Memberships, Super Thanks, Shopping |
| Full YPP | 1,000 subscribers + (4,000 long-form watch hours in 12 months **or** 10M Shorts views in 90 days) | Ad revenue (long + Shorts feed) |

You also need: 2-step verification on the Google account, no active Community Guidelines strikes, an AdSense
account (Studio guides you through it), and a channel located in India (a supported YPP country).

**Watch hours count only from public, non-Short videos.** That is why the daily 12:00 long video matters most:
8–10 minutes × 30 days is the fastest route to 4,000 hours.

## 2. The biggest risk: "inauthentic / mass-produced content"

YPP reviewers reject or demonetise channels whose videos look **templated, repetitive or mass-produced**,
especially with an AI voice. Approval is decided by a human reviewer looking at the channel as a whole.
What the pipeline already does against this:

- **Different opening every time.** It remembers recent openings and refuses to start a new script the same way.
- **Original commentary.** The script rules ask for context and analysis, not a news read-out. Each video
  takes a different angle, built only from verified claims.
- **Varied visuals.** The validator rejects a script that uses one visual type in more than half its scenes.
  Scenes mix licensed clips, photos, timelines, stat cards, quotes and maps.
- **AI disclosure.** Every upload sets YouTube's "altered or synthetic content" flag, and the description
  states that an AI voice is used.

What **you** should add before applying, because these weigh heavily in human review:
1. **A human element.** Record a 20–40 s on-camera or voice intro/outro once a week, or narrate 1–2 long
   videos a month yourself. Even occasional human presence helps the channel pass review.
2. **A channel trailer and "About" text** saying the channel's editorial method: verified sources,
   allegations attributed. `docs/CHANNEL_IDENTITY.md` has the copy.
3. **Reply to comments** in your own voice for the first weeks. Engagement is a ranking signal, and reviewers
   see an active creator.
4. **Remove weak uploads.** Before applying, delete or make private any video that looks broken or
   repetitive. Reviewers sample your most-watched and newest videos.

### Credited YouTube excerpts (turned on by the owner, 2026-12-06)
Videos may include 3–6 s clips from the subject's **own** YouTube uploads, or (owner choice, 2026-12-07)
from official show uploads (Colors, JioHotstar, Sony, MTV…) when the person has no channel of their own.
Broadcasters run Content ID actively, so Bigg Boss-type videos are the likeliest to get claims. Each clip is framed, muted,
narrated over and credited ("Clip: Channel / YouTube"), and all clips together stay under 25% of a video.
The owner accepted the risk. What can still happen:
- **Content ID claim:** the clip owner gets that video's ad revenue, or the video is blocked in some
  countries. A credit does not stop this.
- **Copyright strike** (3 strikes = channel removed), or a YPP rejection for "reused content" if clips
  dominate. Keep the commentary the main thing.
- Auto-pause: the daily run checks recent uploads and pauses excerpts when YouTube reports a copyright
  problem. That needs the full-scope token. Until then, watch YouTube Studio → Copyright yourself.
  Pause or resume by hand: `python cli.py control pause-excerpts` / `resume-excerpts`.

## 3. Advertiser-friendly content (avoiding limited ads, the yellow $ icon)

Celebrity controversy is an ad-sensitive niche. The fact-check gate already holds allegation-heavy,
privacy-sensitive and legal topics. To keep ads at full rate:
- Thumbnails and titles stay factual: no "EXPOSED", no fake crying faces, no shock words. `seo.title_ok`
  enforces banned words.
- No graphic violence, slurs or profanity in narration (script rules).
- Business, career and success-story angles ("Bus driver se 91M subscribers") monetise better than scandal.
  Topic scoring weights evergreen interest.

## 4. Revenue beyond ads (owner actions)

- **Memberships / Super Thanks**: from the early tier.
- **Brand deals** with Indian creator-economy brands: add a business email to the channel's About page.
- **Shopping / affiliate**: only where relevant to a topic. The pipeline does not insert affiliate links.

## 5. Owner checklist

- [ ] Google account: 2-step verification on
- [ ] YouTube API audit requested (otherwise API uploads may stay private) — see README
- [ ] New refresh token with full scopes (`workflows/get_refresh_token.py`): playlists, analytics, comments
- [ ] Channel trailer + About text + business email
- [ ] Weekly human intro/outro or one self-narrated long video a month
- [ ] Studio → Earn → "Get notified when eligible"
- [ ] When eligible: apply, link AdSense, wait for review
