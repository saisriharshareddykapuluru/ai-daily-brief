"""All the knobs for the channel live here."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "output"          # one sub-folder per day
SECRETS_DIR = ROOT / "secrets"        # client_secret.json + token.json (never commit)

CHANNEL_NAME = "Daily Token(AI) Updates"      # shown on screen, thumbnail and descriptions
CHANNEL_SPOKEN = "Daily Token A.I. Updates"    # how the voice says it (the script uses this)
LOOKBACK_HOURS = 24                   # only stories published in this window
MAX_STORIES = 8                       # stories per episode (~5-7 min video)

# Claude writes the script. Needs ANTHROPIC_API_KEY in the environment (or .env).
CLAUDE_MODEL = "claude-opus-5-5"

# Free Microsoft neural voice via edge-tts. Run `.venv/bin/edge-tts --list-voices` for others.
VOICE = "en-US-AndrewMultilingualNeural"
VOICE_RATE = "+5%"

# YouTube upload settings
UPLOAD_PRIVACY = "public"             # what viewers see once the scheduled time arrives
# Daily posting schedule (US Eastern time, because most English-language tech viewers are in the
# US). 8:00 AM ET catches the US morning, UK lunchtime and India's evening (6:30 PM IST).
# The Short goes out at noon ET for a second spike, and its description links the full episode.
POST_TIMEZONE = "America/New_York"
EPISODE_TIME = "08:00"
SHORT_TIME = "12:00"
YOUTUBE_CATEGORY_ID = "28"            # Science & Technology
MADE_FOR_KIDS = False

# RSS / Atom feeds that cover AI news. Add or remove freely.
FEEDS = {
    "TechCrunch": "https://techcrunch.com/category/artificial-intelligence/feed/",
    "The Verge": "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml",
    "VentureBeat": "https://venturebeat.com/category/ai/feed/",
    "MIT Technology Review": "https://www.technologyreview.com/topic/artificial-intelligence/feed",
    "Ars Technica": "https://feeds.arstechnica.com/arstechnica/technology-lab",
    "Wired": "https://www.wired.com/feed/tag/ai/latest/rss",
    "OpenAI": "https://openai.com/news/rss.xml",
    "Google AI": "https://blog.google/technology/ai/rss/",
    "Google DeepMind": "https://deepmind.google/blog/rss.xml",
    "Hugging Face": "https://huggingface.co/blog/feed.xml",
    "NVIDIA": "https://blogs.nvidia.com/feed/",
    "Hacker News": "https://hnrss.org/newest?q=AI+OR+LLM+OR+OpenAI+OR+Anthropic+OR+Gemini&points=100",
    # more variety: research and science, enterprise, Europe/UK, consumer tech
    "The Decoder": "https://the-decoder.com/feed/",
    "MarkTechPost": "https://www.marktechpost.com/feed/",
    "ZDNET": "https://www.zdnet.com/topic/artificial-intelligence/rss.xml",
    "The Register": "https://www.theregister.com/software/ai_ml/headlines.atom",
    "MIT News": "https://news.mit.edu/rss/topic/artificial-intelligence2",
    "ScienceDaily": "https://www.sciencedaily.com/rss/computers_math/artificial_intelligence.xml",
    "Engadget": "https://www.engadget.com/rss.xml",
    "BBC News": "https://feeds.bbci.co.uk/news/technology/rss.xml",
}

# General tech feeds: keep only items that are clearly about AI (words like "model" or "agent" are
# too loose there: car models, travel agents).
STRICT_FEEDS = {"Engadget", "BBC News", "Ars Technica"}
STRICT_KEYWORDS = [
    " ai ", "a.i.", "artificial intelligence", "llm", "chatgpt", "openai", "anthropic", "claude",
    "gemini", "deepmind", "llama", "mistral", "chatbot", "machine learning", "copilot", "grok",
    "perplexity", "generative", "ai-",
]

# Photo credits for each edition are kept in the public repo; descriptions link to them.
REPO_URL = "https://github.com/saisriharshareddykapuluru/ai-daily-brief"

# Used to drop off-topic items from general tech feeds.
AI_KEYWORDS = [
    " ai ", "a.i.", "artificial intelligence", "llm", "gpt", "openai", "anthropic", "claude",
    "gemini", "deepmind", "llama", "mistral", "chatbot", "machine learning", "neural",
    "generative", "agent", "copilot", "nvidia", "model", "robot", "xai", "grok", "perplexity",
]


# Three different shows a day, so the channel isn't one template repeated:
# edition -> (show name on screen and in the title area, accent colour)
SHOWS = {
    "morning": ("MORNING BRIEFING", (0, 214, 255)),    # fast rundown, cyan
    "afternoon": ("DEEP DIVE", (255, 176, 0)),         # one big story explained + quick hits, amber
    "evening": ("THE COUNTDOWN", (186, 104, 255)),     # the day's stories ranked to #1, violet
}
