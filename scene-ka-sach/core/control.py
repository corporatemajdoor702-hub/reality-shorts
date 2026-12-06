"""Automation control: pause/resume and emergency stop. Every pipeline step checks this."""
from database import db


class Stopped(RuntimeError):
    pass


def get(key: str, default: str = "") -> str:
    r = db.one("SELECT value FROM control WHERE key=?", (key,))
    return r["value"] if r else default


def set(key: str, value: str) -> None:  # noqa: A001
    db.ex("INSERT INTO control(key,value,updated_at) VALUES(?,?,CURRENT_TIMESTAMP) "
          "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=CURRENT_TIMESTAMP", (key, value))
    db.event("warn" if key == "emergency_stop" and value == "1" else "info", "control", f"{key}={value}")


def paused() -> bool:
    return get("paused", "0") == "1"


def emergency() -> bool:
    return get("emergency_stop", "0") == "1"


def autonomous_enabled() -> bool:
    """Autonomous publishing needs BOTH the config flag and the runtime switch (set after tests pass)."""
    from core.config import env, settings
    if env("SSK_AUTONOMOUS") == "1":   # GitHub Actions: repo variable set by the owner after reviewing private tests
        return True
    return bool(settings()["publishing"]["autonomous"]) and get("autonomous_publishing", "0") == "1"


def check(step: str = "") -> None:
    if emergency():
        raise Stopped(f"EMERGENCY STOP active — refusing {step}")
    if paused():
        raise Stopped(f"Automation paused — skipping {step}")
