"""No repeats: every edition's script is saved to scripts/YYYY-MM-DD-HH.json, and the next edition
leaves out any story covered in the last 24 hours, whether the same article or the same news from
another outlet."""
import json
import re
from datetime import date, timedelta
from pathlib import Path

import config

SCRIPTS = config.ROOT / "scripts"
_STOP = {"with", "from", "that", "this", "after", "about", "their", "into", "over", "will", "says", "have",
         "more", "than", "what", "your", "they", "been", "just", "news", "launches", "announces", "update"}


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{4,}", text.lower()) if w not in _STOP}


def covered(day: date, exclude: str = "") -> list[dict]:
    """Stories from today's and yesterday's saved scripts (except the file named `exclude`)."""
    out = []
    for d in (day - timedelta(days=1), day):
        for f in sorted(SCRIPTS.glob(f"{d.isoformat()}*.json")):
            if f.stem == exclude:
                continue
            try:
                ep = json.loads(f.read_text())
            except ValueError:
                continue
            for s in ep.get("stories", []):
                text = s["headline"] + " " + " ".join(b["text"] for b in s.get("beats", [])[:2])
                out.append({"headline": s["headline"], "link": s.get("link", ""), "words": _words(text)})
    return out


def is_repeat(item: dict, done: list[dict]) -> bool:
    title = _words(item["title"])
    for c in done:
        if item["link"] and item["link"] == c["link"]:
            return True
        shared = len(title & c["words"])
        if title and shared >= 3 and shared / len(title) >= 0.5:  # same news from another outlet
            return True
    return False


def fresh(items: list[dict], day: date, exclude: str = "") -> tuple[list[dict], list[str]]:
    """(items not covered yet, headlines already covered) for this edition."""
    done = covered(day, exclude)
    keep = [it for it in items if not is_repeat(it, done)]
    return keep, [c["headline"] for c in done]


def repeats(ep, day: date, exclude: str = "") -> list[int]:
    """Indexes of the written stories that were already covered in the last 24 hours."""
    done = covered(day, exclude)
    return [i for i, s in enumerate(ep.stories) if is_repeat({"title": s.headline, "link": s.link}, done)]


def drop_repeats(ep, day: date, exclude: str = "", items: list[dict] | None = None):
    """Last check on the written script: remove any story already covered in the last 24 hours
    (the writer sometimes brings one back), plus its Short beats. Keeps at least 3 stories."""
    done = covered(day, exclude)
    keep = [i for i, s in enumerate(ep.stories)
            if not is_repeat({"title": s.headline,
                              "link": s.link}, done)]
    if len(keep) == len(ep.stories) or len(keep) < 3:
        return ep, []
    dropped = [s.headline for i, s in enumerate(ep.stories) if i not in keep]
    remap = {old + 1: new + 1 for new, old in enumerate(keep)}
    ep.stories = [ep.stories[i] for i in keep]
    beats = []
    for b in ep.short_beats:
        if b.story_index in remap:
            b.story_index = remap[b.story_index]
            beats.append(b)
    ep.short_beats = beats
    return ep, dropped


def recent_leads(day: date, n: int = 3) -> list[str]:
    """Who the last `n` saved editions led with (their thumbnail subject), newest first."""
    files = sorted([f for d in (day - timedelta(days=1), day) for f in SCRIPTS.glob(f"{d.isoformat()}*.json")],
                   key=lambda f: f.stem, reverse=True)
    out = []
    for f in files:
        try:
            v = (json.loads(f.read_text()).get("thumbnail_visual") or "").strip()
        except ValueError:
            continue
        if v and v.lower() not in {o.lower() for o in out}:
            out.append(v)
        if len(out) == n:
            break
    return out
