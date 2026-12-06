from datetime import datetime
from zoneinfo import ZoneInfo
from database import db
from publishing import scheduler

IST = ZoneInfo("Asia/Kolkata")


def test_long_slot_is_tuesday_7pm_ist():
    now = datetime(2026, 12, 6, 10, 0, tzinfo=IST)  # Sunday
    s = scheduler.next_slot("long", now)
    assert s == "2026-12-08T13:30:00Z"              # Tue 19:00 IST
    assert "Tue" in scheduler.to_ist(s)


def test_short_slots_skip_taken_and_lead_time():
    now = datetime(2026, 12, 6, 20, 0, tzinfo=IST)  # Sunday evening -> Monday 18:30 is <24h? (22.5h) -> skip
    first = scheduler.next_slot("short", now)
    assert first == "2026-12-09T13:00:00Z"          # Wed 18:30 IST
    db.ex("INSERT INTO topics(title,normalized) VALUES('t','t')")
    db.ex("INSERT INTO videos(topic_id,kind,publish_at) VALUES(1,'short',?)", (first,))
    assert scheduler.next_slot("short", now) == "2026-12-11T13:00:00Z"  # Fri


def test_four_shorts_one_long_per_week():
    now = datetime(2026, 12, 6, 0, 0, tzinfo=IST)
    shorts = [d for d in scheduler.upcoming_slots("short", now, weeks=1) if (d - now).days < 7]
    longs = [d for d in scheduler.upcoming_slots("long", now, weeks=1) if (d - now).days < 7]
    assert len(shorts) == 4 and len(longs) == 1
