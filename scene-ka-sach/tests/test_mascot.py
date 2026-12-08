import subprocess
from production import mascot


def test_mascot_lipsync_list(tmp_path):
    wav = tmp_path / "v.wav"   # 1 s silence then 1 s tone: mouth closed, then open
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-f", "lavfi",
                    "-i", "sine=f=220:sample_rate=16000", "-filter_complex",
                    "[0]atrim=0:1[a];[1]atrim=0:1[b];[a][b]concat=n=2:v=0:a=1", str(wav)], check=True)
    track = mascot.mouth_track(wav, 30)
    assert len(track) == 60 and set(track[:25]) == {0} and 2 in track[35:]
    lst = mascot.build(wav, 30, 120, tmp_path)
    text = lst.read_text()
    assert text.startswith("ffconcat") and "m2b0.png" in text and (tmp_path / "mascot" / "m0b1.png").exists()
    total = sum(float(l.split()[1]) for l in text.splitlines() if l.startswith("duration"))
    assert abs(total - 2.0) < 0.05
