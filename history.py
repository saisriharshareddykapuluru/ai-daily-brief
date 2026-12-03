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
