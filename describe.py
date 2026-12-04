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


EVERGREEN = ["AI news", "AI news today", "artificial intelligence news", "tech news", "AI updates"]


def names(ep) -> list[str]:
    """The people, companies and products in the episode, most important first: these are the
    words people actually type into YouTube search ('Nvidia news', 'OpenAI news')."""
    from collections import Counter
    count = Counter()
    for rank, st in enumerate(ep.stories):
        for b in st.beats:
            if b.visual_kind in ("person", "company", "product"):
                count[b.visual] += 1 + max(0, 4 - rank)  # the top stories weigh more
    vis = (ep.thumbnail_visual or "").strip()
    if vis and ep.thumbnail_visual_kind in ("person", "company", "product"):
        count[vis] += 100  # the title/thumbnail subject leads
    return [n for n, _ in count.most_common()]


def tags(ep) -> list[str]:
    """Search terms first: the day's names (+ 'news'), the model's tags, then evergreen AI-news terms.
    YouTube allows about 500 characters of tags in all."""
    out, seen = [], set()
    top = names(ep)[:4]
    for t in [*top, *(f"{n} news" for n in top[:3]), *ep.tags, *EVERGREEN]:
        t = t.strip()
        if t and t.lower() not in seen and sum(len(x) + 3 for x in out) + len(t) + 3 <= 480:
            out.append(t)
            seen.add(t.lower())
    return out


def keywords_line(ep, today: date) -> str:
    """First line of the description: what people search for, in plain words."""
    # a plain sentence, not a list of keywords: YouTube treats keyword lists as spam
    top = names(ep)[:3]
    if not top:
        return ""
    who = top[0] if len(top) == 1 else ", ".join(top[:-1]) + " and " + top[-1]
    return f"Today's AI news ({today:%B} {today.day}, {today.year}): the latest from {who}, and what it means."


def _hashtags(tags: list[str], lead: list[str] | None = None) -> str:
    # the first three hashtags show above the title, so lead with #AINews and the day's top names
    out = ["#AINews"] + ["#" + re.sub(r"[^A-Za-z0-9]", "", n) for n in (lead or [])[:2]] + ["#AI", "#ArtificialIntelligence"]
    out = list(dict.fromkeys(h for h in out if len(h) > 2))
    for t in tags:
        h = "#" + re.sub(r"[^A-Za-z0-9]", "", t.title())
        if 3 < len(h) <= 25 and h.lower() not in {x.lower() for x in out}:
            out.append(h)
        if len(out) == 8:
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
    parts = [p for p in (keywords_line(ep, today), _summary(ep.youtube_description)) if p]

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
    parts.append(_hashtags(ep.tags, names(ep)))
    text = "\n\n".join(parts)
    return text + _credits(credits, LIMIT - len(text))


def short(ep, episode_url: str, credits: list[str]) -> str:
    stories = "\n".join(f"• {ep.stories[b.story_index - 1].headline}"
                        for b in ep.short_beats if 0 < b.story_index <= len(ep.stories))
    stories = "\n".join(dict.fromkeys(stories.splitlines()))  # each story once, in order
    text = (f"{ep.short_hook}\n\n{stories}\n\n▶ Full episode with all the sources: {episode_url}\n\n"
            f"🔔 Subscribe for daily AI news.\n\n#Shorts {_hashtags(ep.tags, names(ep))}")
    return text + _credits(credits, LIMIT - len(text))
