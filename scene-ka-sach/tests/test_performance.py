from database import db
from agents.research_agent import performance


def test_performance_lists_best_and_worst():
    assert performance() == "(no data yet)"
    for i, views in enumerate([1880, 48, 977]):
        db.ex("INSERT INTO topics(title,normalized,subject,kind,sensitivity) VALUES(?,?,'Rohit Kalpanik','short','low')",
              (f"Rohit Kalpanik story {i}", f"rk{i}"))
        tid = db.one("SELECT MAX(id) i FROM topics")["i"]
        db.ex("INSERT INTO videos(topic_id,kind,stage,youtube_id,publish_at) VALUES(?,'short','published',?,'2026-01-01T03:30:00Z')",
              (tid, f"yt{i}"))
        db.ex("INSERT INTO analytics(youtube_id,day,views) VALUES(?,'2026-01-03',?)", (f"yt{i}", views))
    out = performance(limit=1)
    assert out.index("1,880") < out.index("WORST") < out.index("48 views")
