from database import db
from workflows.jobs import repeat_of_recent


def _t(title, subject):
    db.ex("INSERT INTO topics(title,normalized,subject,kind,sensitivity) VALUES(?,?,?,'long','low')", (title, title.lower(), subject))
    return db.one("SELECT MAX(id) i FROM topics")["i"]


def test_recent_long_on_same_person_is_a_repeat():
    a = _t("Rohit Kalpanik Ka Alliance Par Palatwaar", "Rohit Kalpanik")
    db.ex("INSERT INTO videos(topic_id,kind,stage) VALUES(?,'long','scheduled')", (a,))
    assert repeat_of_recent(_t("Show Mein Rohit Kalpanik vs Team: Synergy", "Rohit Kalpanik, Chhaya Kalpanik"))
    assert repeat_of_recent(_t("Kalpana Nagar Ka Naya Cafe", "Kalpana Nagar")) is None
