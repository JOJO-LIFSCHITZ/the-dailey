import os
import json
import smtplib
import subprocess
import tempfile
from email.message import EmailMessage

import feedparser
import requests

# ===== Settings =====
FEEDS = [
    {
        "name": "The Daily",
        "url": "https://feeds.simplecast.com/54nAGcIl",
        "type": "podcast",
    },
]
DEFAULT_TO = "jojolifschitz@gmail.com"
# ====================

STATE_FILE = "seen.json"
MAX_MB = 18  # Gmail limit is 25MB, base64 adds ~33%

GMAIL_USER = os.environ["GMAIL_USER"]
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"]
TO_EMAIL = os.environ.get("TO_EMAIL") or DEFAULT_TO
TEST_SEND = os.environ.get("TEST_SEND") == "true"


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def send_mail(subject, body, attachment_path=None):
    msg = EmailMessage()
    msg["From"] = GMAIL_USER
    msg["To"] = TO_EMAIL
    msg["Subject"] = subject
    msg.set_content(body)
    if attachment_path:
        with open(attachment_path, "rb") as f:
            data = f.read()
        msg.add_attachment(
            data,
            maintype="audio",
            subtype="mpeg",
            filename=os.path.basename(attachment_path),
        )
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        server.send_message(msg)


def download_podcast(url, folder):
    path = os.path.join(folder, "episode.mp3")
    headers = {"User-Agent": "Mozilla/5.0"}
    with requests.get(url, headers=headers, stream=True, timeout=180) as r:
        r.raise_for_status()
        with open(path, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 256):
                f.write(chunk)
    return path


def download_youtube(url, folder):
    out = os.path.join(folder, "episode.%(ext)s")
    subprocess.run(
        ["yt-dlp", "-x", "--audio-format", "mp3", "--audio-quality", "5", "-o", out, url],
        check=True,
    )
    return os.path.join(folder, "episode.mp3")


def compress(path, folder):
    """Re-encode to small mono MP3 (fine for speech) so it fits in email."""
    small = os.path.join(folder, "episode_small.mp3")
    subprocess.run(
        ["ffmpeg", "-y", "-i", path, "-ac", "1", "-b:a", "48k", small],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return small


def process_entry(feed, entry):
    title = entry.get("title", "New episode")
    link = entry.get("link", "")
    subject = f"[{feed['name']}] {title}"

    with tempfile.TemporaryDirectory() as tmp:
        try:
            if feed["type"] == "podcast":
                enclosures = entry.get("enclosures", [])
                if not enclosures:
                    send_mail(subject, f"No audio file found.\n{link}")
                    return
                path = download_podcast(enclosures[0]["href"], tmp)
            else:
                path = download_youtube(link, tmp)

            size_mb = os.path.getsize(path) / (1024 * 1024)
            if size_mb > MAX_MB:
                path = compress(path, tmp)
                size_mb = os.path.getsize(path) / (1024 * 1024)

            if size_mb > MAX_MB:
                send_mail(subject, f"File is too big for email ({size_mb:.1f} MB).\n{link}")
            else:
                safe = "".join(c for c in title[:60] if c.isalnum() or c in " -_.,'")
                final_path = os.path.join(tmp, f"{safe or 'episode'}.mp3")
                os.rename(path, final_path)
                send_mail(subject, f"{title}\n{link}", final_path)
        except Exception as e:
            send_mail(subject, f"Could not download the audio.\nError: {e}\n{link}")


def main():
    state = load_state()
    for feed in FEEDS:
        parsed = feedparser.parse(feed["url"])
        entries = parsed.entries
        ids = [e.get("id") or e.get("link") for e in entries]

        if TEST_SEND and entries:
            process_entry(feed, entries[0])
            state.setdefault(feed["url"], ids)
            continue

        # First run for this feed: remember existing episodes, send nothing
        if feed["url"] not in state:
            state[feed["url"]] = ids
            continue

        seen = set(state[feed["url"]])
        for entry, eid in reversed(list(zip(entries, ids))):
            if eid not in seen:
                process_entry(feed, entry)
                seen.add(eid)
        state[feed["url"]] = list(seen)

    save_state(state)


if __name__ == "__main__":
    main()
