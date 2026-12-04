"""Publish an approved day: upload the episode and the Short and schedule them on YouTube.

    .venv/bin/python publish.py              # today's build
    .venv/bin/python publish.py 2026-12-03   # a specific day
    .venv/bin/python publish.py 2026-12-03-18 --private   # one edition (13 / 18 / 23 Irish time)
    .venv/bin/python publish.py --status     # show what's waiting / published
    .venv/bin/python publish.py --now        # post both right away, ignoring the schedule
    .venv/bin/python publish.py 2026-12-04-13 --at 13   # both go public at 13:00 Irish time (now if past)
    .venv/bin/python publish.py --private    # upload both as Private for review; you make them public
                                             # (or schedule them) yourself in the YouTube Studio app

Run this only after you've approved the day's videos. If the posting time has already passed,
the video goes public right away; otherwise YouTube publishes it at the scheduled time.
"""
import json
import os
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import certifi

os.environ.setdefault("SSL_CERT_FILE", certifi.where())

import config  # noqa: E402


def slot(day: date, hhmm: str) -> str | None:
    """UTC RFC 3339 time for hh:mm in the posting timezone on `day`, or None if it has passed."""
    h, m = map(int, hhmm.split(":"))
    when = datetime.combine(day, time(h, m), ZoneInfo(config.POST_TIMEZONE)).astimezone(timezone.utc)
    if when < datetime.now(timezone.utc) + timedelta(minutes=20):  # YouTube needs some lead time
        return None
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def on_the_hour(day: date, hour: int) -> str | None:
    """UTC RFC 3339 time for hour:00 Irish time on `day` (the editions' clock), or None when that's
    less than 3 minutes away or already past: then the video goes public right away."""
    when = datetime.combine(day, time(hour, 0), ZoneInfo("Europe/Dublin")).astimezone(timezone.utc)
    if when < datetime.now(timezone.utc) + timedelta(minutes=3):
        return None
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def status():
    for d in sorted(config.OUTPUT_DIR.glob("20*-*-*"))[-7:]:
        p = d / "post.json"
        if p.exists():
            post = json.loads(p.read_text())
            print(f"{d.name}: {post['status']}  {post.get('episode_url', '')}  {post.get('short_url', '')}")


def main():
    if "--status" in sys.argv:
        return status()
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    name = args[0] if args else date.today().isoformat()  # YYYY-MM-DD or YYYY-MM-DD-HH (an edition)
    day = date.fromisoformat(name[:10])
    path = config.OUTPUT_DIR / name / "post.json"
    if not path.exists():
        raise SystemExit(f"Nothing built for {day} yet ({path} missing). Run run_daily.py first.")
    post = json.loads(path.read_text())
    if post["status"] in ("published", "uploaded_private") and "--force" not in sys.argv:
        raise SystemExit(f"Already published: {post['episode_url']} and {post['short_url']}")

    from upload import upload
    ep, sh = post["episode"], post["short"]
    here = path.parent  # files are looked up next to post.json, so the project folder can move
    for k in ("file", "thumbnail"):
        for d in (ep, sh):
            if k in d:
                d[k] = str(here / Path(d[k]).name)
    private = "--private" in sys.argv  # upload for review; the user publishes in YouTube Studio
    now = "--now" in sys.argv  # skip the schedule and make both public immediately
    ep_at, sh_at = (None, None) if (now or private) else (slot(day, config.EPISODE_TIME), slot(day, config.SHORT_TIME))
    if "--at" in sys.argv and not private:  # --at HH: both go public at HH:00 Irish time on `day`
        ep_at = sh_at = on_the_hour(day, int(sys.argv[sys.argv.index("--at") + 1]))

    def when(at):
        return "private, waiting for your review" if private else ("goes public at " + at if at else "public now")

    # --state FILE: remembers what's already uploaded, so a retry after a failure uploads only
    # what's missing (no duplicates, and no wasted daily YouTube quota)
    state_file = Path(sys.argv[sys.argv.index("--state") + 1]) if "--state" in sys.argv else None
    state = json.loads(state_file.read_text()) if state_file and state_file.exists() else {}

    def save():
        if state_file:
            state_file.write_text(json.dumps(state, indent=1))

    if state.get("episode_url"):
        url = state["episode_url"]
        print(f"Episode already uploaded: {url}")
    else:
        print(f"Uploading episode ({when(ep_at)})")
        url = upload(Path(ep["file"]), Path(ep["thumbnail"]), ep["title"], ep["description"], ep["tags"], ep_at, private)
        state["episode_url"] = url
        save()
        print(f"  {url}")
    if state.get("short_url"):
        short_url = state["short_url"]
        print(f"Short already uploaded: {short_url}")
    else:
        print(f"Uploading Short ({when(sh_at)})")
        short_url = upload(Path(sh["file"]), None, sh["title"], sh["description"].replace("{EPISODE_URL}", url),
                           sh["tags"], sh_at, private)
        state["short_url"] = short_url
        save()
        print(f"  {short_url}")
    post.update(status="uploaded_private" if private else "published", episode_url=url, short_url=short_url,
                episode_public_at="you decide in YouTube Studio" if private else ep_at or "now",
                short_public_at="you decide in YouTube Studio" if private else sh_at or "now")
    path.write_text(json.dumps(post, indent=1, ensure_ascii=False))
    (path.parent / "uploaded.txt").write_text(f"{url}\n{short_url}\n")


if __name__ == "__main__":
    main()
