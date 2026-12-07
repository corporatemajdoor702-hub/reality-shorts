from datetime import datetime
from zoneinfo import ZoneInfo
from database import db
from publishing import scheduler

IST = ZoneInfo("Asia/Kolkata")


def test_long_slot_is_noon_ist_with_lead_time():
    now = datetime(2026, 12, 6, 10, 30, tzinfo=IST)  # Sunday 10:30: noon is inside the lead time but still ahead
    assert scheduler.next_slot("long", now) == "2026-12-06T06:30:00Z"   # -> kept today as a make-up, at 12:00
    db.ex("INSERT INTO topics(title,normalized) VALUES('t0','t0')")
    db.ex("INSERT INTO videos(topic_id,kind,publish_at) VALUES(1,'long','2026-12-06T06:30:00Z')")
    s = scheduler.next_slot("long", now)
    assert s == "2026-12-07T06:30:00Z"              # Mon 12:00 IST
    assert "Mon" in scheduler.to_ist(s)
    early = datetime(2026, 12, 7, 6, 15, tzinfo=IST)  # daily run finishes ~06:15 -> same-day noon is reachable
    assert scheduler.next_slot("long", early) == "2026-12-07T06:30:00Z"


def test_short_slots_skip_taken_and_lead_time():
    now = datetime(2026, 12, 7, 7, 30, tzinfo=IST)  # Monday 07:30: 09:00 is <2h away but still reachable
    db.ex("INSERT INTO topics(title,normalized) VALUES('t','t')")
    got = []
    for _ in range(3):
        s = scheduler.next_slot("short", now)
        got.append(s)
        db.ex("INSERT INTO videos(topic_id,kind,publish_at) VALUES(1,'short',?)", (s,))
    assert got == ["2026-12-07T03:30:00Z", "2026-12-07T12:30:00Z", "2026-12-08T03:30:00Z"]  # 09:00, 18:00, Tue 09:00


def test_daily_two_shorts_one_long():
    now = datetime(2026, 12, 6, 0, 0, tzinfo=IST)
    shorts = [d for d in scheduler.upcoming_slots("short", now, weeks=1) if 1 <= (d - now).days <= 7]
    longs = [d for d in scheduler.upcoming_slots("long", now, weeks=1) if 1 <= (d - now).days <= 7]
    assert len(shorts) == 14 and len(longs) == 7


def test_missed_slots_are_made_up_the_same_day():
    now = datetime(2026, 12, 7, 13, 40, tzinfo=IST)        # Monday: 09:00 Short and 12:00 long missed
    assert scheduler.next_slot("long", now) == "2026-12-07T09:00:00Z"   # 14:30 IST make-up
    db.ex("INSERT INTO topics(title,normalized) VALUES('t','t')")
    s1 = scheduler.next_slot("short", now)
    assert s1 == "2026-12-07T09:00:00Z"                      # 14:30 IST make-up for the 09:00 Short
    db.ex("INSERT INTO videos(topic_id,kind,publish_at) VALUES(1,'short',?)", (s1,))
    assert scheduler.next_slot("short", now) == "2026-12-07T12:30:00Z"   # then the regular 18:00
    late = datetime(2026, 12, 7, 21, 30, tzinfo=IST)        # too late for a make-up: next regular slot
    assert scheduler.next_slot("long", late) == "2026-12-08T06:30:00Z"
