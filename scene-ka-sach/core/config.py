"""Configuration loader: YAML files + environment variables (.env)."""
from __future__ import annotations
import os
from functools import lru_cache
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:  # pragma: no cover
    pass


def _load(name: str) -> dict:
    with open(ROOT / "config" / name, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


@lru_cache
def settings() -> dict:
    return _load("settings.yaml")


@lru_cache
def schedule() -> dict:
    return _load("schedule.yaml")


@lru_cache
def budget() -> dict:
    return _load("budget.yaml")


def env(key: str, default: str | None = None) -> str | None:
    v = os.environ.get(key, default)
    return v if v not in ("", None) else default


def path(key: str) -> Path:
    p = ROOT / settings()["paths"][key]
    if key != "db":
        p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> Path:
    override = env("SSK_DB")
    p = Path(override) if override else ROOT / settings()["paths"]["db"]
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def data(sub: str) -> Path:
    """Data directory (output/, research/dossiers, analytics/reports). SSK_DATA_ROOT redirects it (tests)."""
    base = Path(env("SSK_DATA_ROOT")) if env("SSK_DATA_ROOT") else ROOT
    p = base / sub
    p.mkdir(parents=True, exist_ok=True)
    return p
