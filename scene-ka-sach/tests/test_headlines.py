from production import subtitles


def test_headlines_animate_in(tmp_path):
    words = [("Rohit", 0.2, 0.6), ("Kalpanik", 0.6, 1.1)]
    for kind, (w, h) in (("short", (1080, 1920)), ("long", (1920, 1080))):
        out = subtitles.build([(0.0, words)], w, h, kind, tmp_path / f"{kind}.ass", [(0.1, 3.0, "Naya {show}")])
        ass = out.read_text(encoding="utf-8")
        head = [l for l in ass.splitlines() if ",Head," in l and l.startswith("Dialogue")]
        assert len(head) == 1 and "NAYA (SHOW)" in head[0] and "\\fad(" in head[0]
        assert ("\\t(0,140" in head[0]) if kind == "short" else ("\\move(" in head[0] and "\\clip(" in head[0])
    # too short to read: skipped
    assert not subtitles.headline_events([(0.0, 0.5, "x y")], 1080, 1920, True)
