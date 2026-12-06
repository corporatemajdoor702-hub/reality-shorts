# Content strategy

## About the reference channel
The brief names `youtube.com/@thekabhikabhiaditi` as the niche reference. **It could not be analysed**: the
build environment's network policy blocks youtube.com, and web search returned only an aggregator profile
(describing a channel of that name as lifestyle/travel with ~134K subscribers — unverified and possibly
outdated). No competitor analysis has been invented. To do it properly once you're on an open network:
`YOUTUBE_API_KEY=... python -m analytics.competitor @thekabhikabhiaditi` (pulls public titles, durations,
publishing cadence and view counts via the Data API — metadata only, no content copied).

The strategy below is therefore built from your niche brief.

## Pillars (and playlist)
1. **Rise & fall / untold career stories** — evergreen, search-friendly.
2. **Reality TV files** (Bigg Boss, Roadies, Splitsvilla, Shark Tank India) — seasonal spikes.
3. **Creator business & paisa** — only documented numbers (filings, official statements, funding news).
4. **Controversies — receipts ke saath** — only with ≥2 independent reputable sources, always attributed;
   high-sensitivity topics are held for human review automatically.
5. **Internet culture decoded** — memes, trends, platform changes.

## Formats
- Long (8–12 min, Tuesday 19:00 IST): 11-part documentary structure, chapters, sources in description.
- Shorts (40–60 s, Mon/Wed/Fri/Sat): independent angles derived from the long video's research, each with its own
  hook, script and metadata — never crops of the long video.

## Topic scoring (0–10, weighted)
Audience interest 22% · Search demand 16% · Storytelling 16% · Source availability 14% · Relevance 12% ·
Originality 12% · Feasibility 8%. Source availability is recomputed from the count of reputable domains found;
originality is penalised by similarity to past topics; analytics adjust category weights weekly (bounded ±25%).

## Policy guardrails (YouTube)
- **Altered/synthetic content**: uploads set `containsSyntheticMedia=true`; description discloses AI narration.
- **Inauthentic / mass-produced content** (YPP): every video must add original research, structure and
  commentary — the script validator enforces claim-backed scenes and visual variety; no templated re-reads of news.
- **Harassment & privacy**: private individuals, minors, health and addresses are auto-held.
