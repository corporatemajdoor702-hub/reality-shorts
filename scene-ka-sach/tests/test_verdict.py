from database import db
from agents.factcheck import verdict_for


def _topic(n_claims: int, reputable_urls: int) -> int:
    db.ex("INSERT INTO topics(title,normalized,kind,sensitivity) VALUES('Rohit Kalpanik story','rk','long','low')")
    tid = db.one("SELECT MAX(id) i FROM topics")["i"]
    for i in range(n_claims):
        db.ex("INSERT INTO claims(topic_id,claim_key,claim,claim_type,status) VALUES(?,?,?,'fact','confirmed')",
              (tid, f"C{i+1}", f"fact {i}"))
        cid = db.one("SELECT MAX(id) i FROM claims")["i"]
        url = f"https://news{i % max(reputable_urls, 1)}.example.org/a" if reputable_urls else "https://x.example.net/a"
        db.ex("INSERT INTO sources(claim_id,url,trust) VALUES(?,?,?)",
              (cid, url, "reputable" if reputable_urls else "unknown"))
    return tid


def test_well_sourced_long_stays_long():
    tid = _topic(12, 6)
    assert verdict_for(tid, {}) == ("ready", None)
    assert db.one("SELECT kind FROM topics WHERE id=?", (tid,))["kind"] == "long"


def test_thinly_sourced_long_becomes_short():
    tid = _topic(12, 3)          # enough claims, but only 3 reputable sources: the gate would hold the long video
    verdict, note = verdict_for(tid, {})
    assert verdict == "ready" and "reputable sources" in note
    assert db.one("SELECT kind FROM topics WHERE id=?", (tid,))["kind"] == "short"


def test_no_reputable_sources_is_rejected():
    tid = _topic(12, 0)          # would be held at the gate either way: don't spend money producing it
    assert verdict_for(tid, {})[0] == "reject"
