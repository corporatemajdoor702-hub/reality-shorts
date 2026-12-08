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
    tid = _topic(12, 2)          # enough claims, but only 2 reputable sources: the gate would hold the long video
    verdict, note = verdict_for(tid, {})
    assert verdict == "ready" and "reputable sources" in note
    assert db.one("SELECT kind FROM topics WHERE id=?", (tid,))["kind"] == "short"


def test_no_reputable_sources_is_rejected():
    tid = _topic(12, 0)          # would be held at the gate either way: don't spend money producing it
    assert verdict_for(tid, {})[0] == "reject"


def test_people_around_story_are_avoided_not_held():
    from agents.factcheck import avoid_terms, mentions_avoided
    tid = _topic(12, 6)
    d = {"avoid": ["Chhotu Kalpanik"], "privacy_flags": [],
         "people": [{"name": "Chhotu Kalpanik", "public_figure": False}, {"name": "Rohit Kalpanik", "public_figure": True}]}
    assert verdict_for(tid, d) == ("ready", None)
    assert avoid_terms(d) == ["Chhotu Kalpanik"]
    assert mentions_avoided("Rohit ke bete chhotu kalpanik ne ...", avoid_terms(d)) == ["Chhotu Kalpanik"]
    assert mentions_avoided("Rohit Kalpanik ka show", avoid_terms(d)) == []


def test_story_about_private_matter_is_held():
    tid = _topic(12, 6)
    assert verdict_for(tid, {"privacy_flags": ["story is about a minor's custody"]})[0] == "hold"
    # a private person is always put on the avoid list (claims naming them are excluded, the script can't name them)
    from agents.factcheck import avoid_terms
    assert avoid_terms({"people": [{"name": "Neighbour X", "public_figure": False}]}) == ["Neighbour X"]


def test_script_must_not_name_avoided_people():
    from agents.script_agent import validate
    scene = {"n": 1, "narration": "Chhotu Kalpanik bhi wahan tha.", "claim_refs": ["C1"],
             "visual": {"type": "stock"}, "on_screen_text": ""}
    errs = validate({"scenes": [scene]}, "short", [{"claim_key": "C1", "claim_type": "fact"}], [], ["Chhotu Kalpanik"])
    assert any("must not mention" in e for e in errs)


def test_fewer_facts_make_a_compact_long_video():
    from agents.script_agent import long_minutes, target_words
    tid = _topic(7, 4)           # 7 verified facts, 4 sources: still a long video (owner 2026-12-08), just shorter
    assert verdict_for(tid, {}) == ("ready", None)
    assert db.one("SELECT kind FROM topics WHERE id=?", (tid,))["kind"] == "long"
    assert long_minutes(7) == [5, 7] and long_minutes(12) == [8, 12]
    assert target_words("long", 7)[0] < target_words("long", 12)[0]
    assert verdict_for(_topic(4, 4), {})[0] == "ready"      # 4 facts: a Short instead
