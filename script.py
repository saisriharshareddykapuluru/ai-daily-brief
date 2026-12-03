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

# Length targets. edge-tts reads roughly 2.6 words/sec (episode) and 2.9 words/sec (Short, faster rate).
EPISODE_MIN_WORDS = 700     # ~4.5 min of speech + graphics pauses -> 4.5-5.5 min video
SHORT_MIN_WORDS = 185       # ~62-70 s Short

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
    beats: list[Beat] = Field(description="3-5 beats that together tell the story and why it matters")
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
    youtube_title: str = Field(description="Curiosity-driving YouTube title, max 90 characters, no clickbait lies")
    youtube_description: str = Field(description="2-3 sentence summary plus a line per story with its source link")
    tags: list[str] = Field(description="10-15 YouTube tags")
    thumbnail_text: str = Field(description="3-5 word thumbnail hook")
    thumbnail_visual: str = Field(description="Exact proper name of the person/company the thumbnail should show")
    thumbnail_visual_kind: Kind
    intro: str = Field(description="Spoken cold open, 35-50 words, opens with the single most surprising fact of the day")
    stories: list[Story]
    outro: str = Field(description="Spoken sign-off, 25-35 words, asks viewers to subscribe for tomorrow's update")
    short_title: str = Field(description="YouTube Shorts title, max 70 characters, ends with #Shorts")
    short_hook: str = Field(description="Scroll-stopping first line of the Short, 8-14 words")
    short_hook_visual: str
    short_hook_visual_kind: Kind
    short_beats: list[ShortBeat] = Field(description="8-12 beats covering the 4 most shareable stories, in order")
    short_cta: str = Field(description="8-14 words: follow for daily AI news")


def episode_words(ep: Episode) -> int:
    return len((ep.intro + " " + " ".join(s.narration for s in ep.stories) + " " + ep.outro).split())


def short_words(ep: Episode) -> int:
    return len((ep.short_hook + " " + " ".join(b.text for b in ep.short_beats) + " " + ep.short_cta).split())


SYSTEM = f"""You write the script for "{config.CHANNEL_NAME}", a faceless daily YouTube news show
covering the most important AI news of the last 24 hours. A text-to-speech voice reads it, so
write for the ear: short sentences, no URLs, no emojis, no markdown, spell out abbreviations
the first time. The first 5 seconds decide retention, so open with the most surprising fact.

Accuracy is non-negotiable: only state facts present in the provided articles, attribute claims
to their source, never invent quotes, numbers, names or events. Spell every name, company and
product exactly as the articles do. On-screen text (headlines, bullets) must agree word-for-word
in names and numbers with the narration.

Visuals: the video cuts to a new picture at every beat, showing that beat's `visual`. When a
beat talks about a person, the visual is that person; when it talks about a company, the visual
is that company. Split narration so each beat is about one subject. Tone: sharp, energetic,
explains why each story matters to builders and everyday users."""


def _compact(items, limit=28):
    """The articles as the model sees them: no timestamps, summaries trimmed, at most `limit` items."""
    return [{"source": it["source"], "title": it["title"], "summary": it.get("summary", "")[:300],
             "link": it["link"]} for it in items[:limit]]


def _prompt(items, today, n):
    per_story = max(85, EPISODE_MIN_WORDS // max(n, 1))
    return (
        f"Today is {today:%A, %B %d, %Y}. Here are AI news articles published in the last "
        f"{config.LOOKBACK_HOURS} hours:\n\n{json.dumps(_compact(items), ensure_ascii=False)}\n\n"
        f"Pick the {n} most significant, distinct stories (merge duplicates, skip opinion pieces and "
        f"minor items) and order them from biggest to smallest.\n\n"
        f"LENGTH (required): the main episode is 4.5-5.5 minutes, so each story's beats total "
        f"{per_story}-{per_story + 25} words: what happened, the key details, context, and why it matters. "
        f"Whole episode (intro + stories + outro) at least {EPISODE_MIN_WORDS} words.\n"
        f"The vertical Short must run at least 60 seconds: hook + short_beats + cta together "
        f"{SHORT_MIN_WORDS}-220 words, covering the 4 most shareable stories.\n"
        f"In youtube_description, include each chosen story's link."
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
        intro=f"Welcome to {config.CHANNEL_NAME} for {today:%B %d}. Here's what happened in AI in the last 24 hours.",
        stories=stories,
        outro=f"That's it for today. Subscribe to {config.CHANNEL_NAME} and see you tomorrow.",
        short_title="Today's biggest AI news #Shorts",
        short_hook="Four AI stories you missed today.", short_hook_visual=top_v, short_hook_visual_kind=top_k,
        short_beats=[ShortBeat(story_index=i + 1, text=s.beats[0].text, visual=s.beats[0].visual,
                               visual_kind=s.beats[0].visual_kind) for i, s in enumerate(stories[:4])],
        short_cta="Follow for daily AI news.",
    )


# ---------------------------------------------------------------- free Gemini writer (Google AI Studio key)

_GEMINI = "https://generativelanguage.googleapis.com/v1beta"


def _gemini_models(key: str) -> list[str]:
    """GEMINI_MODEL if set, else Google's "latest flash" alias, then the API's current flash models
    (newest first, stable before preview), then pro."""
    if os.environ.get("GEMINI_MODEL"):
        return [os.environ["GEMINI_MODEL"]]
    import httpx
    r = httpx.get(f"{_GEMINI}/models", params={"pageSize": 1000}, headers={"x-goog-api-key": key}, timeout=30)
    r.raise_for_status()
    names, found = set(), []
    for m in r.json().get("models", []):
        name = m["name"].removeprefix("models/")
        if "generateContent" not in m.get("supportedGenerationMethods", []):
            continue
        names.add(name)
        hit = re.fullmatch(r"gemini-(\d+(?:\.\d+)?)-(flash|pro)((?:-(?:preview|latest|exp|\d[\d-]*))*)", name)
        if hit:
            found.append((hit.group(2) == "flash", float(hit.group(1)), not hit.group(3), name))
    ordered = [n for *_, n in sorted(found, reverse=True)]
    aliases = [a for a in ("gemini-flash-latest",) if a in names]
    print(f"  Gemini models to try: {', '.join(aliases + ordered[:6]) or '(none listed)'}")
    return aliases + ordered or ["gemini-flash-latest"]


def _gemini_ask(key: str, models: list[str], contents: list, rounds: int = 3) -> tuple[str, str]:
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
        wait = min(60 * (rnd + 1), 300)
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
    models, ep = _gemini_models(key), None
    for attempt in range(4):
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
        contents.append({"role": "user", "parts": [{"text": (
            f"Too short. The episode has {ew} words (needs {EPISODE_MIN_WORDS}+) and the Short has {sw} words "
            f"(needs {SHORT_MIN_WORDS}+). Send the whole JSON again at full length, adding real detail and "
            "context from the articles (no filler, no invented facts).")}]})
    if ep is None:
        raise RuntimeError("Gemini never returned a valid script")
    return ep


# ---------------------------------------------------------------- free GitHub Models writer (backup)
# Free with any GitHub account. Inside GitHub Actions it uses the job's own GITHUB_TOKEN (the
# workflow needs `permissions: models: read`), so there's no extra key. Free limits: ~8k tokens in,
# ~4k out per request, and a daily request cap, which is plenty for one script a day.

_GH_MODELS = "https://models.github.ai/inference/chat/completions"


def write_episode_github(items: list[dict], today: date) -> Episode:
    import httpx
    from pydantic import ValidationError

    token = os.environ["GITHUB_TOKEN"]
    models = [m for m in os.environ.get("GITHUB_MODELS", "openai/gpt-4.1,openai/gpt-4o,openai/gpt-4.1-mini").split(",") if m]
    n = min(config.MAX_STORIES, len(items))
    schema = json.dumps(Episode.model_json_schema(), separators=(",", ":"))
    base = (_prompt(items, today, n) + "\n\nReply with ONE JSON object that matches this JSON schema exactly:\n" + schema)
    note, best = "", None
    for attempt in range(6):
        if not models:
            break
        model = models[0]
        try:
            r = httpx.post(_GH_MODELS, timeout=300, headers={
                "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28"}, json={
                "model": model, "temperature": 0.7, "max_tokens": 4000,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": base + note}]})
        except httpx.HTTPError as e:
            print(f"  ! {model}: {e!r}")
            models.pop(0)
            continue
        if r.status_code != 200:
            print(f"  ! {model}: HTTP {r.status_code} {r.text[:200]}")
            models.pop(0)  # rate-limited, too large or unavailable: next model
            continue
        text = r.json()["choices"][0]["message"]["content"] or ""
        try:
            ep = Episode.model_validate_json(text.strip().removeprefix("```json").removesuffix("```").strip())
        except ValidationError as e:
            print(f"  ! {model}: script didn't match the format, asking again")
            note = f"\n\nIMPORTANT: your last answer was invalid ({str(e)[:300]}). Follow the schema exactly."
            continue
        ew, sw = episode_words(ep), short_words(ep)
        print(f"  script written by GitHub Models {model}: episode {ew} words, short {sw} words")
        if best is None or ew + sw > episode_words(best) + short_words(best):
            best = ep
        if ew >= EPISODE_MIN_WORDS and sw >= SHORT_MIN_WORDS:
            return ep
        note = (f"\n\nIMPORTANT: your last script was too short (episode {ew} words, Short {sw} words). "
                f"The episode MUST be at least {EPISODE_MIN_WORDS} words and the Short at least {SHORT_MIN_WORDS} words. "
                "Write every story's beats in full, with real detail and context from the articles.")
    if best is None:
        raise RuntimeError("GitHub Models did not return a valid script")
    return best


def make_episode(items: list[dict], today: date) -> Episode:
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return write_episode(items, today)
    # Free writers: Gemini first, then GitHub Models if Gemini is busy or over its free limit
    tries = []
    if os.environ.get("GEMINI_API_KEY"):
        tries.append(("Gemini", write_episode_gemini))
    if os.environ.get("GITHUB_TOKEN"):
        tries.append(("GitHub Models", write_episode_github))
    for name, writer in tries:
        try:
            print(f"  writing the script with {name}")
            return writer(items, today)
        except Exception as e:  # busy / over the free limit: try the next free writer
            print(f"  ! {name} failed: {str(e)[:300]}")
    if tries:
        raise RuntimeError("No free AI writer could write today's script - try 'Run workflow' again later")
    print("  ! No AI key set - using the basic template script (testing only)")
    return fallback_episode(items, today)
