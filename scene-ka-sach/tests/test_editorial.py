import json
from pathlib import Path
from agents import factcheck, research_agent, script_agent
from agents.textutil import similarity
from publishing import seo

FIX = Path(__file__).parent / "fixtures"


def test_dedupe():
    pool = ["Bigg Boss 17 ke winner ki asli kahani"]
    assert research_agent.is_duplicate("Bigg Boss 17 winner ki asli kahani", "", pool)
    assert not research_agent.is_duplicate("Roadies ke gang leaders ka business", "", pool)
    assert similarity("abc def", "xyz") < 0.3


def test_classify_rules():
    rep = {"url": "https://www.thehindu.com/a", "trust": "reputable", "reachable": True}
    rep2 = {"url": "https://indianexpress.com/b", "trust": "reputable", "reachable": True}
    low = {"url": "https://x.com/rumour", "trust": "low", "reachable": True}
    assert factcheck.classify({"type": "fact"}, [rep]) == "confirmed"
    assert factcheck.classify({"type": "fact", "sensitive": True}, [rep]) == "unverified"
    assert factcheck.classify({"type": "fact", "sensitive": True}, [rep, rep2]) == "confirmed"
    assert factcheck.classify({"type": "allegation"}, [rep, low]) == "unverified"
    assert factcheck.classify({"type": "allegation"}, [rep, rep2]) == "allegation_reported"
    assert factcheck.classify({"type": "speculation"}, [rep, rep2]) == "unverified"
    assert factcheck.classify({"type": "fact"}, [{"url": "https://en.wikipedia.org/x", "trust": "reputable", "reachable": True}]) == "unverified"


def test_trust():
    assert factcheck.trust_of("https://www.reddit.com/r/x") == "low"
    assert factcheck.trust_of("https://www.ndtv.com/x") == "reputable"
    assert factcheck.trust_of("https://randomgossip.blog/x") == "unknown"


def _claims():
    return [{"claim_key": "C1", "claim": "x", "claim_type": "fact", "status": "confirmed"},
            {"claim_key": "C9", "claim": "y", "claim_type": "allegation", "status": "allegation_reported"}]


def test_script_validator_catches_problems():
    sc = {"scenes": [
        {"n": 1, "section": "hook", "narration": "Namaste dosto " + "word " * 120, "claim_refs": ["C1"], "visual": {"type": "title_card"}, "on_screen_text": "ok"},
        {"n": 2, "section": "controversy", "narration": "Usne company se paise churaye. " + "x " * 10, "claim_refs": ["C9"], "visual": {"type": "stock"}, "on_screen_text": "ok"},
        {"n": 3, "section": "facts", "narration": "Kuch aur.", "claim_refs": ["C77"], "visual": {"type": "hologram"}, "on_screen_text": "ok"}]}
    errs = " | ".join(script_agent.validate(sc, "short", _claims(), []))
    assert "banned phrase" in errs
    assert "without attribution" in errs
    assert "unknown/unverified" in errs
    assert "unknown visual type" in errs


def test_demo_scripts_pass_validator():
    claims = [{"claim_key": c["key"], "claim": c["claim"], "claim_type": c["type"], "status": "confirmed"}
              for c in json.loads((FIX / "mock_dossier.json").read_text())["claims"]]
    for kind in ("long", "short"):
        s = json.loads((FIX / f"mock_script_{kind}.json").read_text())
        assert script_agent.validate(s, kind, claims, []) == [], kind


def test_title_accuracy_checks():
    assert seo.title_ok("Is YouTuber ka SHOCKING sach", "")  # clickbait
    assert any("sensitive term" in e for e in seo.title_ok("Creator ka divorce aur fraud", "they launched a brand"))
    assert seo.title_ok("Hostel se Boardroom tak: ek creator ki kahani", "") == []


def test_subtitle_split():
    parts = script_agent.split_subtitles("Yeh ek lamba sentence hai, jo do hisson mein toot jaana chahiye. Aur yeh teesra.", 30)
    assert all(len(p) <= 30 for p in parts) and len(parts) >= 3


def test_corroboration_by_independent_sites():
    a = {"url": "https://smallnews.in/x", "trust": "unknown", "reachable": True}
    b = {"url": "https://othernews.com/y", "trust": "unknown", "reachable": True}
    assert factcheck.classify({"type": "fact"}, [a]) == "unverified"
    assert factcheck.classify({"type": "fact"}, [a, b]) == "confirmed"
    assert factcheck.classify({"type": "fact", "sensitive": True}, [a, b]) == "unverified"
    assert factcheck.classify({"type": "allegation"}, [a, b]) == "unverified"
    assert factcheck.classify({"type": "fact"}, [a, {"url": "https://smallnews.in/z", "trust": "unknown", "reachable": True}]) == "unverified"
