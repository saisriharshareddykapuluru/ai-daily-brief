"""Build the YouTube descriptions in code, simple and the same every time:

    summary
    chapters (clickable timestamps)
    sources (each story's headline + link)
    hashtags
    photo credits (required by the photos' free licences), short, at the very end

Only the content: nothing about how the video is made.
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


def credits_page(credits: list[str], title: str, today: date) -> str:
    """The full photo credits for one edition, kept in the public repo (the description links to it).
    Most photos are free to use only if the photographer and licence are named; this page does that."""
    lines = "\n".join(f"- {c}" for c in credits)
    return (f"# Photo credits: {title}\n\n{config.CHANNEL_NAME}, {today:%B} {today.day}, {today.year}\n\n"
            f"Photos from Wikimedia Commons and Openverse, used under their free licences:\n\n{lines}\n")


def _footer() -> str:
    return f"🔔 Subscribe to {config.CHANNEL_NAME}: the biggest AI news, three times a day."


def _credit_lines(credits: list[str]) -> str:
    """'"File.jpg" by Name (CC BY-SA 4.0) https://...' -> 'Name, CC BY-SA 4.0: https://...'
    (author, licence and source: what the free licences ask for)."""
    out = []
    for c in credits:
        m = re.match(r'^".*?" by (.+) \(([^()]+)\) ?(\S*)$', c)
        out.append(f"{m[1]}, {m[2]}" + (f": {m[3]}" if m[3] else "") if m else c)
    return "📷 Photos\n" + "\n".join(out) if out else ""


def episode(ep, chapters: list[tuple[float, str]], items: list[dict], credits: list[str], today: date) -> str:
    """Summary, chapters, sources, a three-line footer and hashtags. Nothing else."""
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
    parts.append("📰 Sources\n" + "\n".join(lines))
    parts.append(_footer())
    parts.append(_hashtags(ep.tags, names(ep)))
    parts.append(_credit_lines(credits))
    return "\n\n".join(p for p in parts if p)[:LIMIT]


def short(ep, episode_url: str, has_credits: bool) -> str:
    stories = "\n".join(f"• {ep.stories[b.story_index - 1].headline}"
                        for b in ep.short_beats if 0 < b.story_index <= len(ep.stories))
    stories = "\n".join(dict.fromkeys(stories.splitlines()))  # each story once, in order
    text = (f"{ep.short_hook}\n\n{stories}\n\n▶ Full episode with all the sources: {episode_url}\n\n"
            + ("📷 Photo credits are in the full episode's description.\n\n" if has_credits else "")
            + f"#Shorts {_hashtags(ep.tags, names(ep))}")
    return text[:LIMIT]
