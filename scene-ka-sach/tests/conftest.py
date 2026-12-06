import os
import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("SSK_DB", str(tmp_path / "test.db"))
    monkeypatch.setenv("SSK_DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.setenv("SSK_LLM_PROVIDER", "mock")
    monkeypatch.setenv("SSK_TTS_PROVIDER", "espeak")
    monkeypatch.setenv("SSK_OFFLINE", "1")
    monkeypatch.setenv("SSK_X264_PRESET", os.environ.get("SSK_X264_PRESET", "ultrafast"))
    for k in ("GEMINI_API_KEY", "ELEVENLABS_API_KEY", "YOUTUBE_API_KEY", "PEXELS_API_KEY", "PIXABAY_API_KEY",
              "ANTHROPIC_API_KEY", "SSK_AUTONOMOUS", "IG_ACCESS_TOKEN", "IG_USER_ID", "YT_REFRESH_TOKEN", "YT_CLIENT_ID", "YT_CLIENT_SECRET"):
        monkeypatch.delenv(k, raising=False)
    from core.config import settings
    rep = settings()["research"]["reputable_domains"]
    for dom in ("example.org", "example.net"):   # demo fixtures' stand-in publishers
        if dom not in rep:
            rep.append(dom)
    from database import db
    db.init()
    yield tmp_path
