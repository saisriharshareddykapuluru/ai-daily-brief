"""Build the YouTube descriptions in code, so every day has the same complete layout:

    summary
    chapters (clickable timestamps)
    each story's headline + source link
    subscribe line, AI disclosure, hashtags
    image credits (required by the photos' licenses)
"""
import re
from datetime import date
from difflib import SequenceMatcher

import config

LIMIT = 4900  # YouTube allows 5000 characters


def _stamp(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 60:d}:{s % 60:02d}"


def _words(text: str) -> set[str]:
    stop = {"with", "from", "that", "this", "after", "about", "their", "into", "over", "will", "says", "have"}
    return {w for w in re.findall(r"[a-z0-9]{4,}", text.lower()) if w not in stop}


def _link(story, items: list[dict]) -> str:
    """The story's own link when it is one of today's real articles; otherwise the article whose
    title and summary clearly share the story's key words. A wrong link is worse than none."""
    links = {it["link"] for it in items}
    if story.link.startswith("http") and (not items or story.link in links):
        return story.link
    # Backup: same publication, and the article's own title shares most of its key words with the story
    key = _words(story.headline + " " + " ".join(b.text for b in story.beats[:2]))
    best, score = "", 0.0
    for it in items:
        title = _words(it["title"])
        if not title or it["source"].lower() != story.source.lower():
            continue
        shared = len(key & title)
        r = shared / len(title)
        if shared >= 2 and r >= 0.4 and r > score:
            best, score = it["link"], r
    return best


def _summary(text: str) -> str:
    """Just the prose summary: drop any link lines or 'see the links below' filler the model added."""
    keep = [l for l in text.strip().splitlines() if "http" not in l]
    out = "\n".join(keep).strip()
    return re.sub(r"\s*(Check out|See|Find) the links? below[^.]*\.", "", out).strip()


def _hashtags(tags: list[str]) -> str:
    out = ["#AI", "#AINews", "#ArtificialIntelligence"]
    for t in tags:
        h = "#" + re.sub(r"[^A-Za-z0-9]", "", t.title())
        if 3 < len(h) <= 25 and h.lower() not in {x.lower() for x in out}:
            out.append(h)
        if len(out) == 6:
            break
    return " ".join(out)


def _credits(credits: list[str], room: int) -> str:
    if not credits:
        return ""
    full = "\n\nImage credits:\n" + "\n".join(f"- {c}" for c in credits)
    if len(full) <= room:
        return full
    # too long: keep author + licence, drop the long Commons URLs
    short = "\n\nImage credits (Wikimedia Commons):\n" + "\n".join(
        f"- {re.sub(r' https?://\S+', '', c)}" for c in credits)
    return short[:room]


def episode(ep, chapters: list[tuple[float, str]], items: list[dict], credits: list[str], today: date) -> str:
    parts = [_summary(ep.youtube_description)]

    # YouTube turns these into chapters: first at 0:00, at least 3, each 10+ seconds long
    ch = [(t, name) for t, name in chapters]
    ok = [c for k, c in enumerate(ch) if k == len(ch) - 1 or ch[k + 1][0] - c[0] >= 10]
    if len(ok) >= 3 and ok[0][0] == 0:
        parts.append("⏱ Chapters\n" + "\n".join(f"{_stamp(t)} {name}" for t, name in ok))

    lines = []
    for i, s in enumerate(ep.stories, 1):
        link = _link(s, items)
        lines.append(f"{i}. {s.headline} ({s.source})" + (f"\n{link}" if link else ""))
    parts.append("📰 Today's stories and sources\n" + "\n\n".join(lines))

    parts.append(f"🔔 Subscribe to {config.CHANNEL_NAME} for the biggest AI news every day, "
                 f"in about five minutes.")
    parts.append("This video uses an AI-generated voice. Every story is summarised from the reporting "
                 "linked above; check the sources for full details.")
    parts.append(_hashtags(ep.tags))
    text = "\n\n".join(parts)
    return text + _credits(credits, LIMIT - len(text))


def short(ep, episode_url: str, credits: list[str]) -> str:
    stories = "\n".join(f"• {ep.stories[b.story_index - 1].headline}"
                        for b in ep.short_beats if 0 < b.story_index <= len(ep.stories))
    stories = "\n".join(dict.fromkeys(stories.splitlines()))  # each story once, in order
    text = (f"{ep.short_hook}\n\n{stories}\n\n▶ Full episode with all the sources: {episode_url}\n\n"
            f"🔔 Subscribe for daily AI news.\n\n#Shorts {_hashtags(ep.tags)}")
    return text + _credits(credits, LIMIT - len(text))
