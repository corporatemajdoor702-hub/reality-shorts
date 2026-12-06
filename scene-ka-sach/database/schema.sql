PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS control (
  key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS topics (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  normalized TEXT NOT NULL,
  subject TEXT,
  category TEXT,
  angle TEXT,
  kind TEXT DEFAULT 'long',            -- long | short
  parent_topic_id INTEGER,             -- shorts derived from a long topic
  scores_json TEXT,
  score REAL,
  sensitivity TEXT DEFAULT 'low',      -- low | medium | high
  status TEXT DEFAULT 'candidate',     -- candidate|selected|researching|researched|scripted|voiced|rendered|thumbnailed|ready|scheduled|published|held|rejected|failed
  hold_reason TEXT,
  seed_sources_json TEXT,
  search_query TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_topics_status ON topics(status);

CREATE TABLE IF NOT EXISTS claims (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  topic_id INTEGER NOT NULL,
  claim_key TEXT NOT NULL,             -- C1, C2 ... referenced by scripts
  claim TEXT NOT NULL,
  claim_type TEXT NOT NULL,            -- fact | allegation | opinion | speculation
  sensitive INTEGER DEFAULT 0,
  status TEXT NOT NULL,                -- confirmed | allegation_reported | unverified | disputed | rejected
  notes TEXT,
  UNIQUE(topic_id, claim_key)
);

CREATE TABLE IF NOT EXISTS sources (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  claim_id INTEGER NOT NULL,
  url TEXT NOT NULL,
  publisher TEXT,
  published_date TEXT,
  evidence TEXT,
  reachable INTEGER,                   -- NULL unchecked, 1 ok, 0 failed
  trust TEXT                           -- reputable | official | unknown | low
);

CREATE TABLE IF NOT EXISTS videos (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  topic_id INTEGER NOT NULL,
  kind TEXT NOT NULL,                  -- long | short
  workdir TEXT,
  script_path TEXT,
  audio_path TEXT,
  video_path TEXT,
  thumbnail_path TEXT,
  metadata_path TEXT,
  duration_s REAL,
  content_hash TEXT UNIQUE,
  stage TEXT DEFAULT 'new',
  qc_json TEXT,
  youtube_id TEXT UNIQUE,
  privacy TEXT,
  publish_at TEXT,
  playlist TEXT,
  hold_reason TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS assets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  video_id INTEGER,
  path TEXT NOT NULL,
  kind TEXT,                           -- image | video | audio | font | graphic
  origin TEXT NOT NULL,                -- generated | pexels | commons | ai_generated | brand | music_generated
  source_url TEXT,
  author TEXT,
  license TEXT NOT NULL,               -- e.g. 'original', 'Pexels License', 'CC BY-SA 4.0'
  attribution TEXT,
  usage_ok INTEGER NOT NULL DEFAULT 0, -- gate: 1 only when license verified
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS costs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT DEFAULT CURRENT_TIMESTAMP,
  month TEXT NOT NULL,
  service TEXT NOT NULL,
  operation TEXT,
  units REAL,
  unit_name TEXT,
  cost_inr REAL NOT NULL,
  ref TEXT
);

CREATE TABLE IF NOT EXISTS quota (
  day TEXT NOT NULL, api TEXT NOT NULL, units INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(day, api)
);

CREATE TABLE IF NOT EXISTS uploads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  video_id INTEGER NOT NULL,
  youtube_id TEXT,
  action TEXT,
  ok INTEGER,
  detail TEXT,
  ts TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS analytics (
  youtube_id TEXT NOT NULL,
  day TEXT NOT NULL,
  views INTEGER, impressions INTEGER, ctr REAL,
  avg_view_duration REAL, avg_view_pct REAL, watch_minutes REAL,
  subs_gained INTEGER, subs_lost INTEGER,
  PRIMARY KEY(youtube_id, day)
);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT DEFAULT CURRENT_TIMESTAMP,
  level TEXT, source TEXT, message TEXT, ref TEXT
);

CREATE TABLE IF NOT EXISTS ig_queue (
  id INTEGER PRIMARY KEY,
  video_id INTEGER UNIQUE REFERENCES videos(id),
  publish_at TEXT NOT NULL,          -- same UTC slot as the YouTube release
  asset TEXT NOT NULL,               -- encrypted file on the ig-queue release
  caption TEXT,
  status TEXT DEFAULT 'queued',      -- queued | posted | failed | cancelled
  attempts INTEGER DEFAULT 0,
  ig_media_id TEXT,
  error TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
