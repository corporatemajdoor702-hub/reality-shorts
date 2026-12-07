import shutil
import subprocess
from pathlib import Path
from database import db
from workflows import carry


def test_unpublished_video_survives_to_the_next_run(monkeypatch, tmp_path):
    monkeypatch.setenv("SSK_QUEUE_KEY", "test-key")
    store = tmp_path / "release"
    store.mkdir()

    def fake_gh(*args, check=True):
        a = list(args)
        if a[:2] == ["release", "upload"]:
            shutil.copy(a[3], store / Path(a[3]).name)
        elif a[:2] == ["release", "download"]:
            shutil.copy(store / a[a.index("-p") + 1], Path(a[a.index("-D") + 1]))
        elif a[:2] == ["release", "delete-asset"]:
            (store / a[3]).unlink(missing_ok=True)
        return subprocess.CompletedProcess(a, 0, "", "")
    monkeypatch.setattr(carry, "_gh", fake_gh)

    wd = tmp_path / "out" / "topic_0001" / "short"
    (wd / "visuals").mkdir(parents=True)
    (wd / "final_short.mp4").write_bytes(b"video" * 1000)
    (wd / "render.json").write_text("{}")
    (wd / "visuals" / "big.jpg").write_bytes(b"x")
    db.ex("INSERT INTO topics(title,normalized) VALUES('t','t')")
    vid = db.ex("INSERT INTO videos(topic_id,kind,workdir,video_path,stage) VALUES(1,'short',?,?,'ready')",
                (str(wd), str(wd / "final_short.mp4")))
    assert carry.park() == [vid]
    shutil.rmtree(tmp_path / "out")                      # the CI run ends: files are gone
    assert carry.restore() == [vid]
    assert (wd / "final_short.mp4").read_bytes() == b"video" * 1000 and (wd / "render.json").exists()
    assert not (wd / "visuals").exists()                 # heavy intermediates are not carried
    db.ex("UPDATE videos SET youtube_id='abc', stage='scheduled' WHERE id=?", (vid,))
    carry.park()                                         # uploaded: the parked copy is deleted
    assert list(store.iterdir()) == []
