"""Upload a video + thumbnail to YouTube with the Data API v3.

First run opens a browser so you can sign in and allow access; after that the
refresh token in secrets/token.json lets uploads run unattended.
"""
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

import config

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
CLIENT_SECRET = config.SECRETS_DIR / "client_secret.json"
TOKEN = config.SECRETS_DIR / "token.json"


def credentials(interactive: bool = True) -> Credentials:
    creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES) if TOKEN.exists() else None
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    elif interactive:
        if not CLIENT_SECRET.exists():
            raise SystemExit(f"Missing {CLIENT_SECRET} - see README.md step 3.")
        creds = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET), SCOPES).run_local_server(port=0)
    else:
        raise SystemExit("YouTube login expired - run `.venv/bin/python upload.py --login` once.")
    TOKEN.write_text(creds.to_json())
    return creds


def upload(video: Path, thumb: Path | None, title: str, description: str, tags: list[str],
           publish_at: str | None = None, private: bool = False) -> str:
    """publish_at: RFC 3339 UTC time. The video stays private until then, and YouTube makes it public on schedule.
    private=True: upload as Private with no schedule, so it waits for you to publish it in YouTube Studio."""
    yt = build("youtube", "v3", credentials=credentials(interactive=False))
    body = {
        "snippet": {
            "title": title[:100],
            "description": description[:4900],
            "tags": tags,  # describe.tags keeps them under YouTube's 500-character limit
            "categoryId": config.YOUTUBE_CATEGORY_ID,
            "defaultLanguage": "en",       # helps YouTube recommend it to English-speaking viewers
            "defaultAudioLanguage": "en",
        },
        "status": {
            "privacyStatus": "private" if (publish_at or private) else config.UPLOAD_PRIVACY,
            "selfDeclaredMadeForKids": config.MADE_FOR_KIDS,
            "containsSyntheticMedia": False,  # real photos + a generic narrator voice: no realistic altered or generated people or events
            **({"publishAt": publish_at} if publish_at and not private else {}),
        },
    }
    req = yt.videos().insert(part="snippet,status", body=body,
                             media_body=MediaFileUpload(str(video), chunksize=-1, resumable=True))
    resp = None
    while resp is None:  # retries dropped connections and YouTube server errors (5xx) with backoff
        _, resp = req.next_chunk(num_retries=8)
    vid = resp["id"]
    if thumb is None:  # Shorts use a frame from the video
        return f"https://youtu.be/{vid}"
    try:  # custom thumbnails need a phone-verified channel
        yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumb))).execute(num_retries=5)
    except Exception as e:
        print(f"  ! thumbnail not set ({e}). Verify your channel at youtube.com/verify")
    return f"https://youtu.be/{vid}"


if __name__ == "__main__":
    import sys
    if "--thumbnail" in sys.argv:  # upload.py --thumbnail VIDEO_ID picture.jpg : fix an already-uploaded video
        i = sys.argv.index("--thumbnail")
        vid, pic = sys.argv[i + 1].rsplit("/", 1)[-1], sys.argv[i + 2]
        yt = build("youtube", "v3", credentials=credentials(interactive=False))
        yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(pic)).execute(num_retries=5)
        print(f"Thumbnail set on https://youtu.be/{vid}")
    if "--login" in sys.argv:
        config.SECRETS_DIR.mkdir(exist_ok=True)
        credentials(interactive=True)
        print("Logged in. Token saved to", TOKEN)
