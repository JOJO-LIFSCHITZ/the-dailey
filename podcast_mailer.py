import datetime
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
    {
        "name": "Calcalist",
        "url": "https://www.youtube.com/feeds/videos.xml?channel_id=UCnl6VjqWdAIqbuhPb7XR7LA",
        "type": "youtube",
    },
    {
        "name": "Fox News",
        "url": "https://www.youtube.com/feeds/videos.xml?channel_id=UCKubKoe1CBw_-n_GXetEQbg",
        "type": "youtube",
    },
    {
        "name": "Bright Side",
        "url": "https://www.youtube.com/feeds/videos.xml?channel_id=UC4rlAVgAK0SGk-yTfe5PUQw",
        "type": "youtube",
    },
    {
        "name": "Tech Talks Daily",
        "url": "https://techblogwriter.libsyn.com/rss",
        "type": "podcast",
    },
    {
        "name": "TEDTalks",
        "url": "https://feeds.feedburner.com/TEDTalks_audio",
        "type": "podcast",
    },
    {
        "name": "israel news",
        "url": "https://feeds.simplecast.com/ZgXQt_UM",
        "type": "podcast",
    },
    {
        "name": "BBS",
        "url": "https://podcasts.files.bbci.co.uk/p02nq0gn.rss",
        "type": "podcast",
    },
    {
        "name": "The Daily World Brief",
        "url": "https://feed.podbean.com/dailyworldbrief/feed.xml",
        "type": "podcast",
    },
    {
        "name": "cbs news",
        "url": "https://rss.amperwave.net/v2/feed/audacynetwork/4cbf0abf775be3cab2bd61a739939f1b",
        "type": "podcast",
    },
    {
        "name": "חוץ לארץ",
        "url": "https://www.omnycontent.com/d/playlist/397b9456-4f75-4509-acff-ac0600b4a6a4/6b5c19f7-a385-49c0-bb95-ad4a0071daea/08535d76-8bf4-4bf2-af8d-ad4a007205a3/podcast.rss",
        "type": "podcast",
    },
]
DEFAULT_TO = ""
DRIVE_FOLDER_NAME = "Podcasts"
# ====================

STATE_FILE = "seen.json"
MAX_MB = 18  # Gmail limit is 25MB, base64 adds ~33%

GMAIL_USER = os.environ["GMAIL_USER"]
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"]
TO_EMAIL = os.environ.get("TO_EMAIL") or DEFAULT_TO
TEST_SEND = os.environ.get("TEST_SEND") == "true"

GDRIVE_CLIENT_ID = os.environ.get("GDRIVE_CLIENT_ID")
GDRIVE_CLIENT_SECRET = os.environ.get("GDRIVE_CLIENT_SECRET")
GDRIVE_REFRESH_TOKEN = os.environ.get("GDRIVE_REFRESH_TOKEN")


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


# ---------- Google Drive ----------
def drive_enabled():
    return all([GDRIVE_CLIENT_ID, GDRIVE_CLIENT_SECRET, GDRIVE_REFRESH_TOKEN])


def drive_token():
    r = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": GDRIVE_CLIENT_ID,
            "client_secret": GDRIVE_CLIENT_SECRET,
            "refresh_token": GDRIVE_REFRESH_TOKEN,
            "grant_type": "refresh_token",
        },
        timeout=60,
    )
    r.raise_for_status()
    return r.json()["access_token"]


def drive_folder(token):
    headers = {"Authorization": f"Bearer {token}"}
    q = (
        f"name='{DRIVE_FOLDER_NAME}' and "
        "mimeType='application/vnd.google-apps.folder' and trashed=false"
    )
    r = requests.get(
        "https://www.googleapis.com/drive/v3/files",
        headers=headers,
        params={"q": q, "fields": "files(id)"},
        timeout=60,
    )
    r.raise_for_status()
    files = r.json().get("files", [])
    if files:
        return files[0]["id"]
    r = requests.post(
        "https://www.googleapis.com/drive/v3/files",
        headers=headers,
        json={"name": DRIVE_FOLDER_NAME, "mimeType": "application/vnd.google-apps.folder"},
        timeout=60,
    )
    r.raise_for_status()
    return r.json()["id"]

def cleanup_old_drive_files(token, folder_id, max_days=14):
    """מוחק קבצים מתיקיית ה-Drive שנמצאים שם יותר מ-14 ימים"""
    headers = {"Authorization": f"Bearer {token}"}
    cutoff_date = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=max_days)).isoformat()
    q = f"'{folder_id}' in parents and createdTime < '{cutoff_date}' and trashed=false"
    
    try:
        r = requests.get(
            "https://www.googleapis.com/drive/v3/files",
            headers=headers,
            params={"q": q, "fields": "files(id, name, createdTime)"},
            timeout=60,
        )
        r.raise_for_status()
        files = r.json().get("files", [])
        
        for file in files:
            file_id = file["id"]
            del_r = requests.delete(
                f"https://www.googleapis.com/drive/v3/files/{file_id}",
                headers=headers,
                timeout=60,
            )
            del_r.raise_for_status()
            print(f"Deleted old Drive file: {file.get('name')} ({file_id})")
    except Exception as e:
        print(f"Failed to cleanup old Drive files: {e}")
        

def upload_to_drive(path, filename):
    token = drive_token()
    folder_id = drive_folder(token)
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Type": "audio/mpeg",
    }
    meta = {"name": filename, "parents": [folder_id]}
    r = requests.post(
        "https://www.googleapis.com/upload/drive/v3/files"
        "?uploadType=resumable&fields=id,webViewLink",
        headers=headers,
        data=json.dumps(meta),
        timeout=60,
    )
    r.raise_for_status()
    upload_url = r.headers["Location"]
    with open(path, "rb") as f:
        r2 = requests.put(
            upload_url,
            data=f,
            headers={"Content-Type": "audio/mpeg"},
            timeout=900,
        )
    r2.raise_for_status()
    return r2.json().get("webViewLink")
# ----------------------------------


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
        ["ffmpeg", "-y", "-i", path, "-ac", "1", "-b:a", "32k", small],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return small


def process_entry(feed, entry):
    title = entry.get("title", "New episode")
    link = entry.get("link", "")
    subject = f"[{feed['name']}] {title}"
    safe = "".join(c for c in title[:60] if c.isalnum() or c in " -_.,'") or "episode"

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

            # Too big for email -> save the full-quality file to Google Drive
            if size_mb > MAX_MB and drive_enabled():
                try:
                    drive_link = upload_to_drive(path, f"{safe}.mp3")
                    send_mail(
                        subject,
                        "The episode is too big for email, so it was saved to your "
                        f"Google Drive (folder: {DRIVE_FOLDER_NAME}).\n\n"
                        f"{drive_link}\n\n{title}\n{link}",
                    )
                    return
                except Exception as e:
                    print(f"Drive upload failed: {e}")

            # Fallback: compress so it fits in email
            if size_mb > MAX_MB:
                path = compress(path, tmp)
                size_mb = os.path.getsize(path) / (1024 * 1024)

            if size_mb > MAX_MB:
                send_mail(subject, f"File is too big for email ({size_mb:.1f} MB).\n{link}")
            else:
                final_path = os.path.join(tmp, f"{safe}.mp3")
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
