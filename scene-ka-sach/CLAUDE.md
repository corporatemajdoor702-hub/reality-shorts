# CLAUDE.md — working on SCENE KA SACH

## Run / test
- `python -m pytest` (fast unit tests) · `python -m pytest -m e2e` (full offline pipeline, ~6–8 min, needs ffmpeg + espeak-ng)
- Offline/test env vars: `SSK_LLM_PROVIDER=mock` (fixtures in tests/fixtures, `mock_<task>[.<n>].json`),
  `SSK_TTS_PROVIDER=espeak`, `SSK_OFFLINE=1`, `SSK_DB=...`, `SSK_DATA_ROOT=...`, `SSK_X264_PRESET=ultrafast`.
- `python cli.py status|check-setup|research|produce|publish --private-test|dashboard|daemon`

## Non-negotiable rules
- Editorial truth is enforced in code (factcheck.classify, script_agent.validate, seo.title_ok, gate.evaluate).
  Never loosen these to make a test pass — fix the content/fixture instead.
- Never publish publicly unless `gate.evaluate(..., "public")` passes. Autonomy needs config flag + runtime switch
  + `first_test_passed`.
- Every paid call: `budget.guard()` before, `budget.record()` after. New paid services start with cap 0.
- Every external asset goes through `visuals.record_asset()` with its licence; unknown licence => held.
  Exception the owner chose: `production/excerpts.py` credited clips from the subject's own YouTube channel
  (or, with `excerpts.show_clips`, official broadcaster uploads)
  (limits in config `excerpts:`); usage_ok only while excerpts are enabled and not paused.
- Secrets only via `.env`; never commit `.env`, `config/client_secret*.json`, `config/youtube_token.json`.
- Demo/test content uses the fictional "Rohit Kalpanik" and example.org/.net sources — never real people.

## Layout
agents/ (llm, prompts, research_agent, factcheck, script_agent) · voiceovers/tts.py · production/ (brand,
brand_assets, visuals, audio_lib, subtitles, renderer, qc) · thumbnails/generator.py · publishing/ (seo, youtube,
gate, scheduler) · analytics/ (collector, competitor) · dashboard/ · workflows/ (pipeline, jobs, build_n8n,
setup_check) · database/ (schema.sql, db.py) · core/ (config, budget, control, http, log)
