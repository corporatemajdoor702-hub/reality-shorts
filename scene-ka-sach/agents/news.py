"""Grounding-free research sources: news RSS (Google News + Bing) and article text extraction.
Used when Google Search grounding is unavailable (e.g. free-tier Gemini keys). Every URL here comes from a
real feed, and article text is downloaded so claims can be checked against it verbatim."""
from __future__ import annotations
import html
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from core.http import request
from core.log import get

log = get("news")
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}


def _feed(url: str) -> list[dict]:
    try:
        r = request("GET", url, headers=UA, retries=2, timeout=40)
        if not r.ok:
            return []
        root = ET.fromstring(r.content)
    except Exception as e:
        log.warning("feed failed %s: %s", url[:80], e)
        return []
    out = []
    for it in root.iter("item"):
        title = html.unescape((it.findtext("title") or "").strip())
        link = (it.findtext("link") or "").strip()
        src = it.find("source")
        publisher = (src.text if src is not None and src.text else "").strip()
        if "bing.com" in link and "url=" in link:  # Bing apiclick -> real publisher URL
            q = urllib.parse.parse_qs(urllib.parse.urlparse(link).query)
            link = q.get("url", [link])[0]
        if not publisher and " - " in title:
            title, publisher = title.rsplit(" - ", 1)
        if title:
            out.append({"title": title, "url": link, "publisher": publisher, "date": (it.findtext("pubDate") or "")[:16]})
    return out


_PUB_CACHE: list[dict] | None = None


def publisher_items() -> list[dict]:
    """Latest items from the entertainment RSS feeds of publishers on our trusted list (config research.publisher_feeds).
    Their links are ordinary article pages, unlike Google News redirect links. Fetched once per run."""
    global _PUB_CACHE
    if _PUB_CACHE is None:
        from core.config import settings
        _PUB_CACHE = []
        for url in settings()["research"].get("publisher_feeds", []):
            got = _feed(url)
            for g in got:
                g.setdefault("publisher", "")
                g["publisher"] = g["publisher"] or urllib.parse.urlparse(url).netloc.replace("www.", "")
            _PUB_CACHE += got
        log.info("publisher feeds: %d items", len(_PUB_CACHE))
    return _PUB_CACHE


def _mentions(item: dict, query: str) -> bool:
    toks = [t for t in norm(query).split() if len(t) >= 4]
    title = norm(item["title"])
    return bool(toks) and sum(t in title for t in toks) >= min(2, len(toks))


def search(query: str, days: int = 30, limit: int = 20) -> list[dict]:
    q = urllib.parse.quote(f"{query} when:{days}d")
    items = [i for i in publisher_items() if _mentions(i, query)]   # directly readable publisher links first
    items += _feed(f"https://www.bing.com/news/search?q={urllib.parse.quote(query)}&format=rss&cc=in")
    items += _feed(f"https://news.google.com/rss/search?hl=en-IN&gl=IN&ceid=IN:en&q={q}")
    seen, out = set(), []
    for i in items:
        k = i["title"].lower()[:80]
        if k not in seen:
            seen.add(k)
            out.append(i)
    return out[:limit]


def article_text(url: str, max_chars: int = 12000) -> str:
    """Plain text of an article page (paragraph text only). Empty string if not fetchable."""
    if "news.google.com" in url:
        return ""  # JS redirect pages; Bing links resolve to publishers directly
    try:
        r = request("GET", url, headers=UA, retries=1, timeout=30, allow_redirects=True)
        if not r.ok or "html" not in r.headers.get("content-type", ""):
            return ""
        doc = re.sub(r"(?is)<(script|style|noscript|svg|header|footer|nav|aside)[^>]*>.*?</\1>", " ", r.text)
        paras = re.findall(r"(?is)<p[^>]*>(.*?)</p>", doc)
        text = "\n".join(html.unescape(re.sub(r"<[^>]+>", " ", p)) for p in paras)
        text = re.sub(r"[ \t]+", " ", text)
        text = "\n".join(l.strip() for l in text.splitlines() if len(l.strip()) > 40)
        return text[:max_chars]
    except Exception as e:
        log.info("article fetch failed %s: %s", url[:80], e)
        return ""


def norm(s: str) -> str:
    s = html.unescape(s).lower()
    s = re.sub(r"[‘’“”\"'`]", "", s)
    return re.sub(r"\W+", " ", s).strip()


def quote_in(quote: str, text: str) -> bool:
    """True if the evidence quote (normalised) appears in the article text — verbatim check, small slack."""
    q, t = norm(quote), norm(text)
    if len(q) < 25:
        return False
    if q in t:
        return True
    words = q.split()
    # allow a missing word at either end (LLM trimming)
    return " ".join(words[1:]) in t or " ".join(words[:-1]) in t


def polite_pause():
    time.sleep(0.6)
