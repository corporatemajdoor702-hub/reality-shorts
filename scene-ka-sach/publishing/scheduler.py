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


def _iso(dt: datetime) -> str:
    return dt.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")


def catch_up_slot(kind: str, now: datetime | None = None) -> str | None:
    """A slot of today that passed (or is too close for the normal lead time) with nothing in it, e.g. after a
    failed morning run, is made up the same day: at the slot time if still ahead, else ~catch_up_minutes from
    now rounded to the next half hour, as long as that is before catch_up_until (IST)."""
    cfg = schedule()
    now = (now or datetime.now(IST)).astimezone(IST)
    lead = timedelta(minutes=cfg.get("catch_up_minutes", 30))
    today = now.date()
    day_slots = []
    for s in cfg["slots"]:
        if s["kind"] == kind and DAYS.index(s["day"]) == today.weekday():
            hh, mm = map(int, s["time"].split(":"))
            day_slots.append(datetime(today.year, today.month, today.day, hh, mm, tzinfo=IST))
    missed = [d for d in day_slots if d < now + timedelta(hours=cfg["lead_time_hours"])]
    if not missed:
        return None
    lo = _iso(datetime(today.year, today.month, today.day, tzinfo=IST))
    hi = _iso(datetime(today.year, today.month, today.day, tzinfo=IST) + timedelta(days=1))
    have = db.one("SELECT COUNT(*) n FROM videos v JOIN topics t ON t.id=v.topic_id WHERE v.kind=? "
                  "AND v.publish_at >= ? AND v.publish_at < ?", (kind, lo, hi))["n"]
    if have >= len(missed):
        return None
    t = now + lead
    t = t.replace(second=0, microsecond=0) + timedelta(minutes=(30 - t.minute % 30) % 30)
    t = max(t, missed[have])          # a slot still ahead (just inside the lead time) keeps its own time
    hh, mm = map(int, str(cfg.get("catch_up_until", "21:00")).split(":"))
    if t.date() != today or (t.hour, t.minute) > (hh, mm):
        return None
    used = taken()
    while _iso(t) in used:
        t += timedelta(minutes=30)
    later = [d for d in day_slots if d not in missed]
    if later and t >= min(later):     # would collide with today's next regular slot: let it take that one
        return None
    return _iso(t)


def next_slot(kind: str, now: datetime | None = None) -> str | None:
    make_up = catch_up_slot(kind, now)
    if make_up:
        return make_up
    used = taken()
    for dt in upcoming_slots(kind, now):
        iso = dt.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")
        if iso not in used:
            return iso
    return None


def to_ist(iso_utc: str) -> str:
    return datetime.strptime(iso_utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=ZoneInfo("UTC")).astimezone(IST).strftime("%a %d %b %Y, %H:%M IST")
