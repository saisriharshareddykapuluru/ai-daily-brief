"""Turn raw news items into a narrated episode script using Claude.

Every story's narration is split into "beats" (1-2 sentences each). Each beat names exactly
what is on screen while it is spoken (a person, company, product, place, or a generic scene),
so the pictures always follow the voice.
"""
import json
import os
import re
import textwrap
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

import config

# Length targets. edge-tts reads roughly 2.6 words/sec (episode) and 2.4 words/sec (Short, measured on 76 published Shorts).
EPISODE_MIN_WORDS = 700     # ~4.5 min of speech + graphics pauses -> 4.5-5.5 min video
SHORT_MIN_WORDS = 84        # Short 35-45 s: short enough that most viewers watch to the end
SHORT_MAX_WORDS = 106

Kind = Literal["person", "company", "product", "place", "scene"]


class Beat(BaseModel):
    text: str = Field(description="1-2 spoken sentences of narration")
    visual: str = Field(description=(
        "What the viewer sees while this beat is spoken. If the beat names a person, company, product "
        "or place, use its exact proper name as on Wikipedia (e.g. 'Jensen Huang', 'Nvidia', 'ChatGPT', "
        "'Sam Altman', 'European Parliament'). Otherwise a concrete photo-search phrase (e.g. 'courtroom', "
        "'data center servers', 'smartphone app'). Never an abstract idea."))
    visual_kind: Kind


class Story(BaseModel):
    headline: str = Field(description="On-screen headline, max 65 characters, names spelled exactly as in the source")
    source: str = Field(description="Publication the story came from")
    link: str = Field("", description="URL of the article this story is based on, copied exactly from the input")
    beats: list[Beat] = Field(description="3-5 beats that together tell the story and why it matters "
                              "(a deep-dive story: 8-12 beats; a quick hit: 2-3)")
    bullets: list[str] = Field(description="2-3 on-screen key facts, max 55 characters each, each a fact stated in the narration")
    category: str = Field(description="1-2 word tag in caps, e.g. BIG TECH, POLICY, RESEARCH, LAUNCH, FUNDING, SECURITY, CHIPS")

    @property
    def narration(self) -> str:
        return " ".join(b.text for b in self.beats)


class ShortBeat(BaseModel):
    story_index: int = Field(description="1-based index into stories")
    text: str = Field(description="1-2 punchy spoken sentences")
    visual: str = Field(description="Same rules as Beat.visual")
    visual_kind: Kind


class Episode(BaseModel):
    youtube_title: str = Field(description=(
        "Title that makes people click, max 60 characters so it isn't cut off. Lead with the biggest "
        "name or number from the top story, then the stakes or a curiosity gap the video answers "
        "(e.g. 'Nvidia Just Lost Its Biggest Customer. Here's Why'). Must be true to the video; no "
        "generic 'AI News Today', no all-caps sentences, no emojis."))
    youtube_description: str = Field(description="3-4 sentence summary of today's biggest stories for the top of the "
                                     "YouTube description: specific names and facts, no links, no hashtags, no emojis")
    tags: list[str] = Field(description="10-15 YouTube tags")
    thumbnail_text: str = Field(description=(
        "2-4 word thumbnail hook with emotion or stakes (e.g. 'OPENAI BACKS DOWN', '$40B GONE'); "
        "adds to the title instead of repeating it; true to the story"))
    thumbnail_visual: str = Field(description="Exact proper name of the person/company the thumbnail should show")
    thumbnail_visual_kind: Kind
    intro: str = Field(description=(
        "Spoken cold open, 30-45 words. First sentence (max 12 words): the single most surprising "
        "fact of the day, with a name or number, the same story as the title and thumbnail. Then "
        "tease two more stories in one sentence ('Plus...'). Only then say the show's name. Never "
        "start with 'Welcome' or 'Hello'."))
    stories: list[Story]
    outro: str = Field(description=(
        "Spoken sign-off, 25-40 words: ask ONE specific opinion question about the top story for "
        "viewers to answer in the comments, then ask them to like the video and subscribe for the next update"))
    short_title: str = Field(description="YouTube Shorts title, max 55 characters plus ' #Shorts': a famous name "
                             "plus the surprising turn or stakes (e.g. 'Nvidia's CEO Just Warned Congress'), true to the video")
    short_hook: str = Field(description=(
        "Scroll-stopping first line, 6-12 words, said in the first 2 seconds: the single most surprising "
        "true fact of the Short's story, with a famous name or a big number, worded so the viewer needs "
        "the rest to understand it (e.g. 'OpenAI just told its own customers to stop using ChatGPT for this.'). "
        "Never 'Welcome', 'Today in AI', 'Here are' or a question"))
    short_hook_visual: str
    short_hook_visual_kind: Kind
    short_beats: list[ShortBeat] = Field(description=(
        "4-6 beats, ALL about the same ONE story (the most shareable of the day), in this order: "
        "what happened; the detail that makes it surprising; why it matters to ordinary people; "
        "the twist or what happens next; the show's take in one line"))
    short_cta: str = Field(description=(
        "10-16 words: one quick yes-or-no or pick-a-side question about the story to answer in the comments, "
        "then a reason to follow tied to this story (e.g. 'follow to see what Huang does next'). Word it so it flows naturally back into the hook "
        "when the Short loops"))


def episode_words(ep: Episode) -> int:
    return len((ep.intro + " " + " ".join(s.narration for s in ep.stories) + " " + ep.outro).split())


def short_words(ep: Episode) -> int:
    return len((ep.short_hook + " " + " ".join(b.text for b in ep.short_beats) + " " + ep.short_cta).split())


SYSTEM = f"""You write the script for "{config.CHANNEL_NAME}", a faceless YouTube news show
(in spoken lines always write the name as "{config.CHANNEL_SPOKEN}"),
covering the latest AI news, three editions a day (morning, afternoon, evening). A text-to-speech voice reads it, so
write for the ear: short sentences, no URLs, no emojis, no markdown, spell out abbreviations
the first time. The first 5 seconds decide retention, so open with the most surprising fact.

Accuracy is non-negotiable: only state facts present in the provided articles, attribute claims
to their source, never invent quotes, numbers, names or events. Spell every name, company and
product exactly as the articles do. On-screen text (headlines, bullets) must agree word-for-word
in names and numbers with the narration.

Visuals: the video cuts to a new picture at every beat, showing that beat's `visual`. When a
beat talks about a person, the visual is that person; when it talks about a company, the visual
is that company. Split narration so each beat is about one subject. Tone: sharp, energetic,
explains why each story matters to builders and everyday users.

Have a point of view - this is what makes the show worth watching instead of reading the
headlines: end each main story with one "take" beat in the show's own voice - why it really
matters, who wins and who loses, what it signals for the next few months, or how it compares
with something viewers already know. Frame it as analysis ("Our read:", "The bigger picture:",
"Here's what most coverage misses:") and vary the phrasing. A take is opinion and reasoning
only: it must never add facts, numbers or events that are not in the articles.

Keep people watching: every story's first beat opens with its most striking fact, not
background. At the end of the second story add one sentence teasing the most surprising story
still to come, without naming its punchline. No filler phrases ("in other news", "moving on").

The Short works like the Shorts that reach millions: ONE story, not a news round-up. Pick the
story in this order (from the channel's own numbers: its four biggest Shorts, about 1,000 views
each, were all about a famous person doing something surprising; none of the others passed 220):
1. a person most viewers know by name (a celebrity, a famous founder or CEO, a world leader) who
   did, said, lost, quit, risked or was accused of something surprising;
   someone only tech insiders know (a company president, a researcher, a startup founder) does
   NOT count, and neither does routine business such as budgets, valuations or hiring plans;
2. if no such story is in the articles: something that directly hits ordinary people's money, job,
   phone or privacy, from a brand everyone knows.
Never pick model releases, benchmarks, funding rounds or developer tools for the Short. For a
person story, put their full name in the first three words of short_title and short_hook, and make
them short_hook_visual (kind "person"). Never force a person into a story they are not in, and
report anything alleged as an allegation, with who says so. Viewers swipe away within 2 seconds unless the
hook grabs them, so the hook opens a question that only the rest of the Short answers, and the
answer comes in the last beats, never in the first. Fast, punchy, one idea per beat, every
sentence moves the story forward, plain words a 14-year-old understands, no warm-up sentences.
Big but true: keep the real limits in the Short (only in a lab, only 36 percent, not yet
approved), never claim more than the article says, and keep the take proportional ("a step
toward", not "privacy is over"); feelings like "experts are worried" only when the article says so.

YouTube monetization rules (the channel must stay eligible for ads):
- Original work: write every sentence in your own words. Never copy or closely paraphrase a
  sentence from an article, and never just read headlines out; explain, connect and analyse.
- Honest packaging: the title, thumbnail text, Short title and hook must describe what the video
  actually says. No fake urgency ("BREAKING", "SHOCKING"), no claims the video does not back up,
  no misleading numbers, no implying a person said or did something they did not.
- Advertiser-friendly: no profanity or slurs, no graphic detail about deaths, injuries or
  violence, no sexual content, no mocking any group. Report politics, lawsuits and tragedies
  neutrally and briefly, without sensational words.
- No medical, legal or financial advice; no telling viewers to buy or sell any stock or coin."""


def _compact(items, limit=36):
    """The articles as the model sees them: no timestamps, summaries trimmed, at most `limit` items,
    taken in turn from each outlet (newest first within each) so one busy outlet can't crowd out the rest."""
    by_source: dict[str, list] = {}
    for it in items:
        by_source.setdefault(it["source"], []).append(it)
    mixed = []
    while len(mixed) < limit and any(by_source.values()):
        for lst in by_source.values():
            if lst and len(mixed) < limit:
                mixed.append(lst.pop(0))
    return [{"source": it["source"], "title": it["title"], "summary": it.get("summary", "")[:300],
             "link": it["link"]} for it in mixed]


EDITION = ""        # "morning" / "afternoon" / "evening", set by make_episode
AVOID: list[str] = []  # stories already covered in the last 24 hours, set by make_episode
RECENT_LEADS: list[str] = []  # who the last few editions led with, set by make_episode


def episode_target(n: int) -> int:
    """Minimum episode words for n stories: ~700 (4.5-5.5 min) with 6+ stories; quieter editions
    with fewer new stories are shorter rather than padded."""
    return 700 if n >= 6 else max(420, 120 * n + 80)


def _format(n: int, per_story: int) -> str:
    """Each edition is its own show with its own structure."""
    if EDITION == "afternoon":
        return (f"FORMAT - DEEP DIVE: story 1 is a deep dive on the single most important story: 8-12 beats, "
                f"{max(300, EPISODE_MIN_WORDS // 2)}-{max(300, EPISODE_MIN_WORDS // 2) + 120} words - what happened, the "
                f"background, how it works, who is affected, what supporters and critics say (only from the "
                f"articles), what to watch next, and the take. Then {max(n - 1, 2)} QUICK HITS, each 2-3 beats and "
                f"60-90 words (a quick hit may skip the take). Pick stories and order them by importance. The intro "
                f"says it's the deep dive on <topic>. The title is about the deep-dive story.\n")
    if EDITION == "evening":
        return (f"FORMAT - THE COUNTDOWN: the day's {n} biggest stories ranked as a countdown. List the stories in "
                f"PLAY order: the smallest first (#{n}) and the biggest LAST (#1). Each story's first beat says its "
                f"rank ('Number {n}:', ... 'And number one:'), and each story ends with a one-line verdict on who "
                f"wins or loses today. The intro teases what's at number one without giving it away; build "
                f"suspense toward it. Each story's beats total {per_story}-{per_story + 25} words. The title and "
                f"thumbnail are about the number-one story.\n")
    return (f"FORMAT - MORNING BRIEFING: a fast, energetic rundown of the {n} biggest stories, biggest first. "
            f"Each story's beats total {per_story}-{per_story + 25} words: what happened, the key details, "
            f"context, and the take.\n")


def _prompt(items, today, n):
    per_story = max(85, EPISODE_MIN_WORDS // max(n, 1))
    show = config.SHOWS.get(EDITION, ("", None))[0].title()
    edition = (f"This is the {EDITION} edition, a show called '{show}'. Say the show name in the intro "
               f"after the hook. End the outro by inviting viewers to the next update (don't say "
               f"'see you tomorrow' unless this is the evening edition).\n") if EDITION else ""
    avoid = ("ALREADY COVERED in recent editions - do NOT cover these stories again, even if "
             "another outlet reports them differently:\n" + "\n".join(f"- {h}" for h in AVOID[-60:]) + "\n\n") if AVOID else ""
    lead = (" Recent editions led with " + ", ".join(RECENT_LEADS) + ": lead this one with a different "
            "company or person (they may still appear further down).") if RECENT_LEADS else ""
    return (
        f"{edition}{avoid}"
        f"Today is {today:%A, %B %d, %Y}. Here are AI news articles published in the last "
        f"{config.LOOKBACK_HOURS} hours:\n\n{json.dumps(_compact(items), ensure_ascii=False)}\n\n"
        f"Pick the {n} most significant, distinct stories (merge duplicates, skip opinion pieces and "
        f"minor items).\n"
        f"VARIETY (required): viewers watch several editions a day, so don't make every episode about the "
        f"same few giants. At most one story per company. Mix the areas: new products and tools, research "
        f"and science, money and business, laws and policy, and how AI changes jobs and everyday life; "
        f"take stories from several different outlets, not one or two.{lead}\n\n{_format(n, per_story)}"
        f"LENGTH (required): the main episode is {EPISODE_MIN_WORDS / 150:.1f}+ minutes. "
        f"Whole episode (intro + stories + outro) at least {EPISODE_MIN_WORDS} words.\n"
        f"The vertical Short runs 35-45 seconds: hook + short_beats + cta together "
        f"{SHORT_MIN_WORDS + 5}-{SHORT_MAX_WORDS - 5} words, all about ONE story: the most shareable one, not necessarily the episode's lead.\n"
        f"Set each story's link to its article URL exactly as given. youtube_description is only the 3-4 "
        f"sentence summary (the links, chapters and hashtags are added automatically)."
    )


def write_episode(items: list[dict], today: date) -> Episode:
    import anthropic

    client = anthropic.Anthropic()
    n = min(config.MAX_STORIES, len(items))
    messages = [{"role": "user", "content": _prompt(items, today, n)}]
    for attempt in range(3):
        response = client.beta.messages.parse(
            model=config.CLAUDE_MODEL,
            max_tokens=16000,
            system=SYSTEM,
            messages=messages,
            output_format=Episode,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # if the model declines, the API retries on a fallback model
        )
        ep = response.parsed_output
        if response.stop_reason == "refusal" or ep is None:
            raise RuntimeError(f"Claude did not return a script (stop_reason={response.stop_reason})")
        ew, sw = episode_words(ep), short_words(ep)
        print(f"  script: episode {ew} words, short {sw} words")
        if ew >= EPISODE_MIN_WORDS and sw >= SHORT_MIN_WORDS:
            return ep
        messages += [
            {"role": "assistant", "content": response.content},
            {"role": "user", "content": (
                f"Too short. The episode has {ew} words (needs {EPISODE_MIN_WORDS}+) and the Short has "
                f"{sw} words (needs {SHORT_MIN_WORDS}+). Rewrite the whole episode at full length, adding real "
                f"detail and context from the articles (no filler, no invented facts).")},
        ]
    return ep


# ---------------------------------------------------------------- no-API template (testing only)

_STOP = {"The", "A", "An", "How", "Why", "What", "New", "This", "In", "On", "After", "Its", "It", "And", "Don’t", "Don't"}


def _subject(text: str) -> tuple[str, str]:
    """Crude proper-noun guess so template mode still shows something relevant."""
    for m in re.finditer(r"[A-Z][\w’'.-]*(?:\s+[A-Z][\w’'.-]*)*", text):
        name = " ".join(w for w in m.group(0).split() if w not in _STOP).strip(" ’'s")
        if len(name) > 2:
            return name, "person" if len(name.split()) == 2 else "company"
    return "artificial intelligence", "scene"


def fallback_episode(items: list[dict], today: date) -> Episode:
    picks = items[: config.MAX_STORIES]
    stories = []
    for it in picks:
        v, k = _subject(it["title"])
        v2, k2 = _subject(it["summary"]) if it["summary"] else (v, k)
        sentences = re.split(r"(?<=[.!?])\s+", it["summary"])[:3]
        beats = [Beat(text=f"From {it['source']}: {it['title']}.", visual=v, visual_kind=k)]
        beats += [Beat(text=s, visual=v2 if i == 0 else v, visual_kind=k2 if i == 0 else k)
                  for i, s in enumerate(sentences) if s]
        stories.append(Story(headline=it["title"], source=it["source"], beats=beats,
                             bullets=[f"Source: {it['source']}"], category="AI NEWS"))
    top_v, top_k = _subject(picks[0]["title"])
    return Episode(
        youtube_title=f"AI News Today: {textwrap.shorten(picks[0]['title'], 70, placeholder='…')}",
        youtube_description="Today's biggest AI stories.\n\n" + "\n".join(f"- {it['title']} ({it['link']})" for it in picks),
        tags=["AI news", "artificial intelligence", "OpenAI", "Anthropic", "Google Gemini", "tech news"],
        thumbnail_text="Today in AI", thumbnail_visual=top_v, thumbnail_visual_kind=top_k,
        intro=f"Welcome to {config.CHANNEL_SPOKEN} for {today:%B %d}. Here's what happened in AI in the last 24 hours.",
        stories=stories,
        outro=f"That's it for today. Subscribe to {config.CHANNEL_SPOKEN} and see you tomorrow.",
        short_title="Today's biggest AI news #Shorts",
        short_hook="Four AI stories you missed today.", short_hook_visual=top_v, short_hook_visual_kind=top_k,
        short_beats=[ShortBeat(story_index=i + 1, text=s.beats[0].text, visual=s.beats[0].visual,
                               visual_kind=s.beats[0].visual_kind) for i, s in enumerate(stories[:4])],
        short_cta="Follow for daily AI news.",
    )


# ---------------------------------------------------------------- free Gemini writer (Google AI Studio key)

_GEMINI = "https://generativelanguage.googleapis.com/v1beta"


def _gemini_models(key: str) -> list[str]:
    """GEMINI_MODEL if set, else every Gemini text model the key can use, best first: full flash
    models (newest first, the "latest" alias first), then flash-lite, then pro. Which ones answer on
    the free tier changes minute to minute, so the writer walks this whole list."""
    if os.environ.get("GEMINI_MODEL"):
        return [os.environ["GEMINI_MODEL"]]
    import httpx
    r = httpx.get(f"{_GEMINI}/models", params={"pageSize": 1000}, headers={"x-goog-api-key": key}, timeout=30)
    r.raise_for_status()
    ranked = []
    for m in r.json().get("models", []):
        name = m["name"].removeprefix("models/")
        if ("generateContent" not in m.get("supportedGenerationMethods", []) or not name.startswith("gemini")
                or re.search(r"image|tts|live|audio|embed|omni|customtools|robotics|computer", name)):
            continue
        kind = 0 if re.search(r"flash(?!-lite)", name) else 1 if "flash-lite" in name else 2 if "pro" in name else 9
        if kind == 9:
            continue
        ver = re.search(r"gemini-(\d+(?:\.\d+)?)", name)
        ranked.append((kind, -(float(ver.group(1)) if ver else 99.0), "preview" in name, name))
    models = [n for *_, n in sorted(ranked)]
    print(f"  Gemini models to try: {', '.join(models)}")
    return models or ["gemini-flash-latest"]


def _gemini_ask(key: str, models: list[str], contents: list, rounds: int = 6) -> tuple[str, str]:
    """Ask the first model that answers. The free tier is often busy (503) or rate-limited (429), so
    when every model is busy, wait and go round again. Models that are
    gone or not on the free tier (400/403/404) are dropped for good."""
    import time
    import httpx
    errors = []
    for rnd in range(rounds):
        for model in list(models):
            try:
                r = httpx.post(f"{_GEMINI}/models/{model}:generateContent", headers={"x-goog-api-key": key},
                               timeout=300, json={
                                   "systemInstruction": {"parts": [{"text": SYSTEM}]}, "contents": contents,
                                   "generationConfig": {"responseMimeType": "application/json", "temperature": 0.7,
                                                        "maxOutputTokens": 16000}})
            except httpx.HTTPError as e:
                errors.append(f"{model}: {e!r}")
                print(f"  ! {errors[-1]}")
                continue
            if r.status_code in (400, 403, 404):
                models.remove(model)
                print(f"  ! {model}: HTTP {r.status_code} (not available, skipping it)")
                continue
            if r.status_code in (429, 500, 503):
                errors.append(f"{model}: HTTP {r.status_code} {r.text[:160]}")
                print(f"  ! {model}: HTTP {r.status_code} (busy or over the free limit)")
                continue
            r.raise_for_status()
            cand = r.json()["candidates"][0]
            text = "".join(p.get("text", "") for p in cand["content"]["parts"] if not p.get("thought"))
            print(f"  script written by {model}")
            return model, text
        if not models:
            break
        if rnd == rounds - 1:
            break
        wait = 60 * (rnd + 1)
        print(f"  all Gemini models busy, waiting {wait}s (round {rnd + 1}/{rounds})")
        time.sleep(wait)
    raise RuntimeError("No Gemini model answered:\n" + "\n".join(errors[-8:]))


def write_episode_gemini(items: list[dict], today: date) -> Episode:
    import httpx
    from pydantic import ValidationError

    key = os.environ["GEMINI_API_KEY"]
    n = min(config.MAX_STORIES, len(items))
    prompt = (_prompt(items, today, n) + "\n\nReply with ONE JSON object (no markdown fences) that matches this "
              "JSON schema exactly:\n" + json.dumps(Episode.model_json_schema()))
    contents = [{"role": "user", "parts": [{"text": prompt}]}]
    models, ep, best = _gemini_models(key), None, None
    for attempt in range(6):
        model, text = _gemini_ask(key, models, contents)
        models = [model] + [m for m in models if m != model]  # stick with the model that worked
        contents.append({"role": "model", "parts": [{"text": text}]})
        try:
            ep = Episode.model_validate_json(text.strip().removeprefix("```json").removesuffix("```").strip())
        except ValidationError as e:
            contents.append({"role": "user", "parts": [{"text": f"That JSON doesn't match the schema: {e}. "
                                                                 "Send the whole corrected JSON object."}]})
            continue
        ew, sw = episode_words(ep), short_words(ep)
        print(f"  script: episode {ew} words, short {sw} words")
        if ew >= EPISODE_MIN_WORDS and sw >= SHORT_MIN_WORDS:
            return ep
        fix = []
        if ew < EPISODE_MIN_WORDS:
            fix.append(f"The episode has {ew} words but needs at least {EPISODE_MIN_WORDS + 60}: keep the same "
                       "format, and add real detail and context from the articles to the stories.")
        if sw < SHORT_MIN_WORDS:
            fix.append(f"The Short (short_hook + short_beats + short_cta) has {sw} words but needs at least "
                       f"{SHORT_MIN_WORDS + 10} (and at most {SHORT_MAX_WORDS}): use 5 short_beats of 13-16 words each.")
        contents.append({"role": "user", "parts": [{"text": "Too short. " + " ".join(fix) + (
            " Send the whole JSON again, everything else unchanged, with no filler and no invented facts.")}]})
        best = ep if best is None or episode_words(ep) + short_words(ep) > episode_words(best) + short_words(best) else best
    if best is not None:
        print("  ! script still under the target length after retries, using the longest version")
        return best
    if ep is None:
        raise RuntimeError("Gemini never returned a valid script")
    return ep




def trim_short(ep: Episode) -> Episode:
    """Keep the Short within 35-45 seconds: drop beats from the end (the call to action stays)."""
    while short_words(ep) > SHORT_MAX_WORDS and len(ep.short_beats) > 3:
        ep.short_beats.pop()
    return ep


def make_episode(items: list[dict], today: date, edition: str = "", avoid: list[str] | None = None) -> Episode:
    return trim_short(_make_episode(items, today, edition, avoid))


def _make_episode(items: list[dict], today: date, edition: str = "", avoid: list[str] | None = None) -> Episode:
    global EDITION, AVOID, EPISODE_MIN_WORDS, RECENT_LEADS
    EDITION, AVOID = edition, list(avoid or [])
    import history
    RECENT_LEADS = history.recent_leads(today)
    EPISODE_MIN_WORDS = episode_target(min(config.MAX_STORIES, len(items)))
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return write_episode(items, today)
    if os.environ.get("GEMINI_API_KEY"):
        return write_episode_gemini(items, today)
    if os.environ.get("GITHUB_ACTIONS"):
        # the template only reads other outlets' headlines out: never publish that (reused content)
        raise RuntimeError("No AI key set - not publishing a template script")
    print("  ! No AI key set - using the basic template script (testing only)")
    return fallback_episode(items, today)
