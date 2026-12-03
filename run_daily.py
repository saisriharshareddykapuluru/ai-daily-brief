"""Daily job: gather news -> write script -> voice + video -> wait for approval -> publish.

    .venv/bin/python run_daily.py              # build today's episode + Short, ready for approval
    .venv/bin/python publish.py                # after you approve: upload + schedule both
    .venv/bin/python run_daily.py --episode output/2026-12-03/episode.json --no-upload   # re-render an edited script
"""
import json
import re
import os
import sys
from datetime import date
from pathlib import Path

import certifi

os.environ.setdefault("SSL_CERT_FILE", certifi.where())  # python.org builds ship without CA certs

import config  # noqa: E402


def load_env():
    env = config.ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


def main():
    load_env()
    import images
    from media import build_all
    from news import gather
    from script import make_episode

    # --day YYYY-MM-DD: build for that date (the cloud render uses the script's date)
    today = date.fromisoformat(sys.argv[sys.argv.index("--day") + 1]) if "--day" in sys.argv else date.today()
    day_dir = config.OUTPUT_DIR / today.isoformat()
    day_dir.mkdir(parents=True, exist_ok=True)
    done = day_dir / "uploaded.txt"
    if done.exists() and "--force" not in sys.argv:
        print(f"Already uploaded today: {done.read_text().strip()}")
        return

    if "--episode" in sys.argv:  # re-render from a reviewed / hand-edited script
        from script import Episode
        src = Path(sys.argv[sys.argv.index("--episode") + 1])
        print(f"1-2/5 Using script {src}")
        episode = Episode.model_validate_json(src.read_text())
    else:
        print("1/5 Gathering news")
        items = gather()
        (day_dir / "news.json").write_text(json.dumps(items, indent=1, ensure_ascii=False))
        if len(items) < 3:
            raise SystemExit(f"Only {len(items)} stories found - skipping today.")
        print(f"2/5 Writing script from {len(items)} stories")
        episode = make_episode(items, today)
    (day_dir / "episode.json").write_text(episode.model_dump_json(indent=1))

    print("3/5 Finding the right picture for every beat")
    credits, found = [], {}

    def find_visual(subject, kind):
        key = (subject.lower(), kind)
        if key not in found:
            res = images.find(subject, kind, day_dir / "photos" / re.sub(r"\W+", "_", subject)[:40])
            for r in res:
                if r["credit"] and r["credit"] not in credits:
                    credits.append(r["credit"])
            # no usable photo: show the name itself (people/companies) or a neutral backdrop (scenes)
            found[key] = [str(r["path"]) for r in res] or ([f"card:{subject}"] if kind != "scene" else [len(found) * 7 + 1])
            print(f"  {subject} ({kind}): {len(res)} pictures")
        return found[key]

    print("4/5 Building video + Short")
    out = build_all(episode, find_visual, today, day_dir)
    print(f"  video: {out['video']} ({out['long_seconds'] / 60:.1f} min)\n  short: {out['short']} ({out['short_seconds']:.0f}s)")
    description = episode.youtube_description
    if credits:
        description += "\n\nImage credits:\n" + "\n".join(f"- {c}" for c in credits)
    short_title = episode.short_title if "#shorts" in episode.short_title.lower() else episode.short_title + " #Shorts"
    short_desc = f"{episode.short_hook}\n\nFull episode: {{EPISODE_URL}}\n\n#Shorts #AI #AINews" + (
        "\n\nImage credits:\n" + "\n".join(f"- {c}" for c in credits) if credits else "")
    post = {
        "status": "awaiting_approval",
        "episode": {"file": str(out["video"]), "thumbnail": str(out["thumbnail"]), "title": episode.youtube_title,
                    "description": description, "tags": episode.tags, "minutes": round(out["long_seconds"] / 60, 1)},
        "short": {"file": str(out["short"]), "title": short_title, "description": short_desc,
                  "tags": episode.tags, "seconds": round(out["short_seconds"])},
        "headlines": [s.headline for s in episode.stories],
    }
    (day_dir / "post.json").write_text(json.dumps(post, indent=1, ensure_ascii=False))
    print(f"5/5 Ready for approval: {day_dir / 'post.json'}")
    print(f"  title: {episode.youtube_title}")
    print(f"  short: {short_title}")


if __name__ == "__main__":
    main()
