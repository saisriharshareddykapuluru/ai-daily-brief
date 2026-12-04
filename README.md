# AI Daily Brief: automated faceless AI-news channel

Every day the job makes **one full episode (16:9, 4.5–6 min) and one Short (9:16, 60–80 s)** and uploads both:

1. **Gathers news.** It pulls AI stories published in the last 24 hours from 12 RSS feeds (TechCrunch, The Verge, Wired, OpenAI, Google, DeepMind, Hugging Face, NVIDIA, Hacker News and others). It drops off-topic items and merges duplicate stories.
2. **Writes the script.** Claude (`claude-opus-5-5`) picks the 8 biggest stories. It writes each story's narration as **beats** of 1–2 sentences, and each beat names exactly what should be on screen while it's spoken (for example "Jensen Huang", "Nvidia" or "United States Capitol"). Claude also writes the bullets, title, description with source links, tags and the thumbnail. If the script comes in under the length target (700+ words for the episode, 185+ for the Short), it's sent back to Claude to expand with more detail from the articles.
3. **Finds the right picture for every beat.** For a person, company, product or place, it uses that subject's own Wikipedia photo, Wikimedia Commons photos with the subject's name in the file name, and the official logo for companies and products. Claude also looks at every candidate photo and rejects any that don't actually show the subject. Generic scenes like "data center" come from Pexels or Openverse. If no photo of a subject can be found, the screen shows the subject's name as a title card, never an unrelated picture. Only free licenses are used: public domain, CC0, CC BY and CC BY-SA. Each photographer is credited in the description, and the job never takes the news sites' own photos.
4. **Records the voice.** A free Microsoft neural voice reads the script through `edge-tts`. The Short uses a faster read.
5. **Renders the episode like a news broadcast.** Each beat is voiced separately, so the picture cuts to the new subject exactly when its name is spoken. It has full-screen photos with slow pan and zoom, crossfades and flash cuts, and a cold-open title. Each story gets a red category tag and a headline bar that slides in. Fact cards appear during the story, a headline ticker scrolls along the bottom, and the channel name and date stay on screen. The soundtrack has a music bed that dips while the voice talks, whoosh sounds between stories, and loudness set to YouTube's level (−14 LUFS).
6. **Renders the Short.** It's vertical, 35–45 seconds long (short enough that most viewers watch to the end), and covers the 2–3 most shareable stories. Its pictures are synced to the voice the same way. It has big word-by-word captions with the spoken word highlighted, a headline card, a progress bar and faster music.
7. **Uploads both to YouTube.** The episode gets a photo thumbnail. The Short links to the full episode. Both are marked as containing synthetic media.

Each day's files go into `output/YYYY-MM-DD/`: `news.json`, `episode.json`, `photos/`, `video.mp4`, `short.mp4` and `thumbnail.jpg`.

## How it runs now (free, in the cloud)

The daily job runs on **GitHub Actions** in the private repo `saisriharshareddykapuluru/ai-daily-brief`, so the Mac can be off:

- **When:** three editions a day at 1 PM, 6 PM and 11 PM Irish time, all year (8 AM, 1 PM and 6 PM in New York, for US viewers) (`.github/workflows/daily.yml`), each an episode + a Short (6 uploads, YouTube's free daily API limit). The workflow wakes up twice an hour around each edition, starting an hour before it. If an edition is due and not finished, it builds it early, so it's ready to go public exactly on the hour; a failed attempt is retried by the next wake-up, reusing the saved script and uploading only what's missing (`scripts/state/`), so nothing is posted twice. A run takes about 30 minutes.
- **Three shows, not one template:** 1 PM *Morning Briefing* (fast rundown, cyan), 6 PM *Deep Dive* (one big story explained, then quick hits, amber), 11 PM *The Countdown* (the day's stories ranked to #1, violet). Each story ends with the channel's own take (analysis only, no new facts). Shows and colours are in `config.SHOWS`; the formats are in `script._format`.
- **No repeats:** each edition's script is saved to `scripts/YYYY-MM-DD-HH.json`, and `history.py` leaves out any story covered in the last 24 hours. An edition with fewer than 3 new stories is skipped.
- **Script:** written by Google **Gemini** on the free tier (`GEMINI_API_KEY` secret). The code tries every Gemini model the key can use, best first, and waits and retries when the free models are busy. If an Anthropic key is set instead, Claude writes it.
- **Voice:** Microsoft's free voice, retried up to 8 times. If it keeps failing, the whole track switches to the **Piper** voice, which runs on GitHub's machine.
- **Upload:** both videos are uploaded scheduled to go **Public** exactly at the edition's hour (`publish.py --at HH`), or right away if the build finished late. To go back to reviewing first, change `--at "$SLOT"` to `--private` in `daily.yml`.
- **Secrets** (repo Settings → Secrets → Actions): `GEMINI_API_KEY`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_TOKEN`, optional `PEXELS_API_KEY`.
- **Google app:** "AI Daily Brief Uploader" is In production, so the YouTube login doesn't expire weekly. Its homepage and privacy policy live at https://saisriharshareddykapuluru.github.io/ai-daily-brief-site/.

**Quick checks** (Actions tab → Run workflow, about 1–3 minutes each, nothing is uploaded):
- **Check script writer:** gathers today's news and has Gemini write a script.
- **Check voice:** tests Microsoft's voice and the Piper backup.
- **Check YouTube login:** confirms the saved login still works.

**If a day fails:** GitHub emails you. Run the matching quick check to see which step broke, then press **Run workflow** on "Daily AI news". To fix a script by hand, put the edited JSON at `scripts/YYYY-MM-DD.json` and run the workflow with that date.

**If the YouTube login stops working** (for example after a Google password change), run this on the Mac:
```bash
rm -f secrets/token.json && .venv/bin/python upload.py --login && ../tools/gh secret set YOUTUBE_TOKEN < secrets/token.json
```

The sections below describe the original Mac setup, which still works for local runs.

## One-time setup

### 1. Create the channel
Make a Google account (or a Brand Account) and create the YouTube channel. Verify it at youtube.com/verify. Verification lets you set custom thumbnails and upload videos longer than 15 minutes.

### 2. Add an Anthropic API key
Get a key from console.anthropic.com. Then:
```bash
cp .env.example .env    # then paste your key after ANTHROPIC_API_KEY=
```
The cost is roughly $0.05–0.15 per episode. Without a key, the job still runs, but it uses a plain template script that only works for testing.

### 2b. (Recommended) Add a free Pexels key for better photos
Get a key at pexels.com/api and add `PEXELS_API_KEY=...` to `.env`. Pexels has high-quality stock photos that are free for commercial use and need no credit. Without a key, the job still finds photos through Openverse.

### 2c. (Optional) Use your own music
By default the job generates its own copyright-free background music. To use your own tracks instead, put royalty-free `.mp3` files in `assets/music/`. The YouTube Audio Library is a good source. The job picks a different track each day.

### 3. Create YouTube API credentials
1. Go to console.cloud.google.com and create a project.
2. Under **APIs & Services → Library**, enable the **YouTube Data API v3**.
3. Set up the **OAuth consent screen** with user type External. Add your channel's Google account as a test user.
4. **Publish the consent screen to "In production".** In Testing mode, the login stops working every 7 days.
5. Under **Credentials**, choose **Create OAuth client ID**, then **Desktop app**. Download the JSON file and save it as `secrets/client_secret.json`.
6. Log in once. A browser window opens; pick your channel's account:
   ```bash
   .venv/bin/python upload.py --login
   ```

> **Important:** YouTube locks every video uploaded from an API project it hasn't audited to **Private**. To get public uploads, fill in the *YouTube API Services – Audit and Quota Extension* form, which is linked from the YouTube API docs. Approval usually takes a few days to a few weeks. Until then, the videos upload as private and you set them to Public in YouTube Studio with one click.

### 4. Test it
```bash
.venv/bin/python run_daily.py --no-upload   # builds today's video only
.venv/bin/python run_daily.py               # builds and uploads
```

### Checking the words before publishing
Each day's script is saved as `output/YYYY-MM-DD/episode.json`. To fix a word, a name, or a picture subject (the `visual` field), edit that file and re-render:
```bash
.venv/bin/python run_daily.py --episode output/2026-12-03/episode.json --no-upload
```
On-screen text shrinks to fit instead of being cut off, and the Short's captions come word-for-word from the spoken audio.

### 5. Schedule the daily run
```bash
./install_schedule.sh 7 0     # every day at 7:00 (runs on wake if the Mac was asleep)
```
A run takes roughly 8–12 minutes on this Mac. The log is in `output/daily.log`. To stop the schedule, run `./install_schedule.sh --remove`. The job won't upload twice on the same day.

## Settings (`config.py`)
- `UPLOAD_PRIVACY`: switch it from `"private"` to `"public"` once your API project passes the audit.
- `CHANNEL_NAME`, `VOICE`, `MAX_STORIES`, `FEEDS`: change the branding, the voice, the episode length and the news sources. To list the available voices, run `.venv/bin/edge-tts --list-voices`.

## Monetization
YouTube demonetizes channels for "inauthentic / mass-produced" content. Videos that look templated and repetitive are the main risk. To stay eligible:
- Check the script before it goes public, at least for the first few weeks.
- Add your own analysis or opinion where you can.
- Change the visuals over time.
- Keep the synthetic-media disclosure turned on. The uploader already turns it on.

## Growth tips
- The episode and the Short go up at the same time each day. Pick a time that suits your audience; around 7–9 am US Eastern works well for tech news.
- The Short's description links to the full episode. Shorts bring in new viewers, and the long episodes turn them into subscribers.
- In YouTube Studio, check which thumbnail and title styles get the best click-through rate after a couple of weeks. You can change the style in `media.thumbnail()` and in the prompt in `script.py`.
