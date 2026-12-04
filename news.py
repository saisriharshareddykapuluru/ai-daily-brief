"""Collect AI news from the last N hours across RSS feeds."""
import html
import re
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher

import certifi
import feedparser
import httpx

import config


def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _published(entry):
    for key in ("published_parsed", "updated_parsed"):
        t = entry.get(key)
        if t:
            return datetime(*t[:6], tzinfo=timezone.utc)
    return None


def _is_ai(item) -> bool:
    blob = f" {item['title']} {item['summary']} ".lower()
    words = config.STRICT_KEYWORDS if item["source"] in config.STRICT_FEEDS else config.AI_KEYWORDS
    return any(k in blob for k in words)


def _dedupe(items):
    kept = []
    for it in items:
        if all(SequenceMatcher(None, it["title"].lower(), k["title"].lower()).ratio() < 0.6 for k in kept):
            kept.append(it)
    return kept


def gather(hours: int = config.LOOKBACK_HOURS):
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    items = []
    for source, url in config.FEEDS.items():
        try:
            r = httpx.get(url, headers={"User-Agent": "Mozilla/5.0 (ai-news-digest)"},
                          follow_redirects=True, timeout=20, verify=certifi.where())
            feed = feedparser.parse(r.content)
        except Exception as e:  # one bad feed shouldn't kill the run
            print(f"  ! {source}: {e}")
            continue
        n = 0
        for e in feed.entries:
            when = _published(e)
            if not when or when < cutoff:
                continue
            item = {
                "source": source,
                "title": _clean(e.get("title", "")),
                "summary": _clean(e.get("summary", ""))[:800],
                "link": e.get("link", ""),
                "published": when.isoformat(),
            }
            if item["title"] and _is_ai(item):
                items.append(item)
                n += 1
        print(f"  {source}: {n} stories")
    items.sort(key=lambda x: x["published"], reverse=True)
    return _dedupe(items)


if __name__ == "__main__":
    for s in gather():
        print(f"- [{s['source']}] {s['title']}")
