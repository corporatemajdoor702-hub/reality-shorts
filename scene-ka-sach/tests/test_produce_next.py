from database import db
from workflows import jobs, pipeline


def test_keeps_looking_for_the_daily_long_video(monkeypatch):
    for score in (90, 80, 70):
        db.ex("INSERT INTO topics(title,normalized,kind,status,score) VALUES(?,?,'long','researched',?)",
              (f"t{score}", f"t{score}", score))
    calls = []

    def fake_produce(tid):
        calls.append(tid)
        kind = "short" if tid == 1 else "long"        # topic 1 was only good enough for a Short
        db.ex("UPDATE topics SET status='scripted' WHERE id=?", (tid,))
        vid = db.ex("INSERT INTO videos(topic_id,kind,stage) VALUES(?,?,'ready')", (tid, kind))
        return {"topic": tid, "videos": [vid]}
    monkeypatch.setattr(pipeline, "produce_topic", fake_produce)
    res = jobs.produce_next("long")
    assert calls == [1, 2]                              # stopped once a long video existed
    assert res["topics"] == [1, 2] and len(res["videos"]) == 2


def test_short_only_note_is_not_a_hold():
    db.ex("INSERT INTO topics(title,normalized,status,hold_reason) VALUES('x','x','researched','short only: 2 reputable sources (long needs 5)')")
    db.ex("INSERT INTO topics(title,normalized,status,score) VALUES('y','y','candidate',1)")
    jobs.produce_next("long")
    assert db.one("SELECT hold_reason FROM topics WHERE id=1")["hold_reason"] is None
