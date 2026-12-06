import re
import unicodedata
from difflib import SequenceMatcher

STOP = set("the a an of and ka ki ke hai hain se mein me ko aur ne is to in on for with kya kaise kyun".split())


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    s = re.sub(r"[^\w\s]", " ", s)
    return " ".join(w for w in s.split() if w not in STOP)


def similarity(a: str, b: str) -> float:
    na, nb = normalize(a), normalize(b)
    ta, tb = set(na.split()), set(nb.split())
    jac = len(ta & tb) / max(1, len(ta | tb))
    return max(jac, SequenceMatcher(None, na, nb).ratio())


def words(s: str) -> int:
    return len(re.findall(r"\S+", s))


def domain(url: str) -> str:
    m = re.match(r"https?://([^/]+)", url or "")
    d = (m.group(1) if m else "").lower()
    return d[4:] if d.startswith("www.") else d
