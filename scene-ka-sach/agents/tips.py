"""Owner tips: trending Reels / Shorts / posts the owner sends as GitHub issues.

How the owner uses it (works from the GitHub phone app): open an issue in the repo whose title starts with
"tip" (e.g. "Tip", "tip: Elvish ka naya reel"), paste one or more links in the body, optionally a line about
what it is. Only issues opened by the repository OWNER are read (the repo is public).

Each link is read with yt-dlp (YouTube, Instagram Reels, Facebook, X... whatever it can read publicly): title,
caption/description, uploader, and captions for YouTube. The tips go to the top of the research list and topics
built on them get a score bonus. A tip is only a lead: the story still goes through the normal fact-check
(sources, verbatim quotes, allegation rules), so a reel about a private person or an unverifiable claim is not
produced. Each processed issue gets a comment saying what happened, and is closed.
"""
from __future__ import annotations
import json
import re
import subprocess
from core.config import env
from core.log import get

log = get("tips")
URL = re.compile(r"https?://[^\s)>\]]+")


def _gh(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], capture_output=True, text=True, timeout=60)


def open_tips() -> list[dict]:
    owner = env("GITHUB_REPOSITORY_OWNER")
    if not owner or not env("GH_TOKEN") or env("SSK_OFFLINE") == "1":
        return []
    r = _gh("issue", "list", "--state", "open", "--author", owner, "--limit", "20", "--json", "number,title,body")
    if r.returncode != 0:
        log.warning("could not read tip issues: %s", r.stderr.strip()[-200:])
        return []
    return [i for i in json.loads(r.stdout or "[]") if i["title"].strip().lower().startswith(("tip", "trend"))]


def signals(issues: list[dict]) -> list[dict]:
    """Research items for the tips. Unreadable links still count, with the owner's own words as the text."""
    from agents import social
    out = []
    for i in issues:
        text = f"{i['title']}\n{i.get('body') or ''}"
        note = URL.sub("", text).replace("\n", " ").strip()
        for url in list(dict.fromkeys(URL.findall(text)))[:5]:
            v = None
            try:
                v = social.yt_source(url, captions=True)
            except Exception as e:  # noqa: BLE001
                log.warning("tip link unreadable %s: %s", url, e)
            if v:
                what = (v["title"] or v["description"][:160]).replace("\n", " ")
                out.append({"title": f"[OWNER TIP #{i['number']}] {what[:200]} | owner note: {note[:160]}",
                            "url": v["url"], "publisher": f"{v['platform'] or 'Video'}: {v['channel']}",
                            "date": v["date"], "tip_issue": i["number"]})
            else:
                out.append({"title": f"[OWNER TIP #{i['number']}] (link not readable) owner note: {note[:200]}",
                            "url": url, "publisher": "owner tip", "date": "", "tip_issue": i["number"]})
    return out


def report(issues: list[dict], used: dict[int, list[str]]) -> None:
    """Comment on and close every processed tip issue."""
    for i in issues:
        titles = used.get(i["number"], [])
        if titles:
            msg = ("Thanks! Turned into topic(s):\n" + "\n".join(f"- {t}" for t in titles) +
                   "\n\nIt still has to pass fact-check (sources + verbatim quotes) before a video is made.")
        else:
            msg = ("Read this tip, but couldn't build a genuine story from it this time (no public figure, "
                   "not enough verifiable coverage, or the link couldn't be read). Add a line about who it is / "
                   "what happened and open a new tip if you want me to try again.")
        _gh("issue", "comment", str(i["number"]), "--body", msg)
        _gh("issue", "close", str(i["number"]))
