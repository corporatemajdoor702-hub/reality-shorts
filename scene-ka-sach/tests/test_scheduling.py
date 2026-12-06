from datetime import datetime
from zoneinfo import ZoneInfo
from database import db
from publishing import scheduler

IST = ZoneInfo("Asia/Kolkata")


def test_long_slot_is_noon_ist_with_lead_time():
    now = datetime(2026, 12, 6, 10, 30, tzinfo=IST)  # Sunday 10:30 -> Sunday noon is <2h away -> Monday 12:00
    s = scheduler.next_slot("long", now)
    assert s == "2026-12-07T06:30:00Z"              # Mon 12:00 IST
    assert "Mon" in scheduler.to_ist(s)
    early = datetime(2026, 12, 7, 6, 15, tzinfo=IST)  # daily run finishes ~06:15 -> same-day noon is reachable
    assert scheduler.next_slot("long", early) == "2026-12-07T06:30:00Z"


def test_short_slots_skip_taken_and_lead_time():
    now = datetime(2026, 12, 7, 7, 30, tzinfo=IST)  # Monday 07:30 -> 09:00 is <2h away -> skip to 18:00
    first = scheduler.next_slot("short", now)
    assert first == "2026-12-07T12:30:00Z"          # Mon 18:00 IST
    db.ex("INSERT INTO topics(title,normalized) VALUES('t','t')")
    db.ex("INSERT INTO videos(topic_id,kind,publish_at) VALUES(1,'short',?)", (first,))
    assert scheduler.next_slot("short", now) == "2026-12-08T03:30:00Z"  # Tue 09:00 IST


def test_daily_two_shorts_one_long():
    now = datetime(2026, 12, 6, 0, 0, tzinfo=IST)
    shorts = [d for d in scheduler.upcoming_slots("short", now, weeks=1) if 1 <= (d - now).days <= 7]
    longs = [d for d in scheduler.upcoming_slots("long", now, weeks=1) if 1 <= (d - now).days <= 7]
    assert len(shorts) == 14 and len(longs) == 7
