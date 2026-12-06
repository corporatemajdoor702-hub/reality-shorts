"""Publishing calendar (IST) -> next free slot -> RFC3339 UTC publishAt."""
from __future__ import annotations
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from core.config import schedule
from database import db

IST = ZoneInfo("Asia/Kolkata")
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def upcoming_slots(kind: str, now: datetime | None = None, weeks: int = 4) -> list[datetime]:
    cfg = schedule()
    now = (now or datetime.now(IST)).astimezone(IST)
    earliest = now + timedelta(hours=cfg["lead_time_hours"])
    out = []
    for d in range(weeks * 7 + 1):
        day = (now + timedelta(days=d)).date()
        for s in cfg["slots"]:
            if s["kind"] != kind or DAYS.index(s["day"]) != day.weekday():
                continue
            hh, mm = map(int, s["time"].split(":"))
            dt = datetime(day.year, day.month, day.day, hh, mm, tzinfo=IST)
            if dt >= earliest:
                out.append(dt)
    return sorted(out)


def taken() -> set[str]:
    return {r["publish_at"] for r in db.q("SELECT publish_at FROM videos WHERE publish_at IS NOT NULL")}


def next_slot(kind: str, now: datetime | None = None) -> str | None:
    used = taken()
    for dt in upcoming_slots(kind, now):
        iso = dt.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")
        if iso not in used:
            return iso
    return None


def to_ist(iso_utc: str) -> str:
    return datetime.strptime(iso_utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=ZoneInfo("UTC")).astimezone(IST).strftime("%a %d %b %Y, %H:%M IST")
