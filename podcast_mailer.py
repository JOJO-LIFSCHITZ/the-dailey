import datetime
import json
import os
import smtplib
import tempfile
from email.message import EmailMessage
from pathlib import Path

import feedparser
import requests

# ===== Settings =====
FEEDS = [
    "https://feeds.simplecast.com/54nAGcIl",
    "https://techblogwriter.libsyn.com/rss",
    "https://feeds.feedburner.com/TEDTalks_audio",
    "https://feeds.simplecast.com/ZgXQt_UM",
    "https://podcasts.files.bbci.co.uk/p02nq0gn.rss",
    "https://feed.podbean.com/dailyworldbrief/feed.xml",
    "https://rss.amperwave.net/v2/feed/audacynetwork/4cbf0abf775be3cab2bd61a739939f1b",
    "https://www.omnycontent.com/d/playlist/397b9456-4f75-4509-acff-ac0600b4a6a4/6b5c19f7-a385-49c0-bb95-ad4a0071daea/08535d76-8bf4-4bf2-af8d-ad4a007205a3/podcast.rss",
    "https://feeds.megaphone.fm/GLT1412515089",
    "https://omnycontent.com/d/playlist/e73c998e-6e60-432f-8610-ae210140c5b1/A91018A4-EA4F-4130-BF55-AE270180C327/44710ECC-10BB-48D1-93C7-AE270180C33E/podcast.rss",
    "https://www.omnycontent.com/d/playlist/2ee97a4e-8795-4260-9648-accf00a38c6a/ac2da21e-2193-4683-bcb5-accf011076ad/409bad89-c4c2-46cb-b69b-accf01152781/podcast.rss",
    "https://www.spreaker.com/show/6951904/episodes/feed",
    "https://feeds.simplecast.com/qm_9xx0g",
    "https://feeds.simplecast.com/JZSQrle9",
]

DEFAULT_TO = ""
DRIVE_FOLDER_NAME = "Podcasts"
LOCAL_DOWNLOAD_DIR = "downloads"  # תיקייה מקומית לגיבוי ב-Artifacts
# ====================

STATE_FILE = "seen.json"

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


def send_mail(subject, body):
    msg = EmailMessage()
    msg["From"] = GMAIL_USER
    msg["To"] = TO_EMAIL
    msg["Subject"] = subject
    msg.set_content(body)

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        server.send_message(msg)


# ---------- Google Drive ----------
def drive_token():
    payload = {
        "client_id": GDRIVE_CLIENT_ID,
        "client_secret": GDRIVE_CLIENT_SECRET,
        "refresh_token": GDRIVE_REFRESH_TOKEN,
        "grant_type": "refresh_token",
    }
    r = requests.post(
        "https://oauth2.googleapis.com/token",
        data=payload,
        timeout=60,
    )
    if r.status_code != 200:
        print(f"OAuth Error Response: {r.text}")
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

    cleanup_old_drive_files(token, folder_id, max_days=14)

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


def process_entry(feed_title, entry):
    title = entry.get("title", "New episode")
    link = entry.get("link", "")
    subject = f"[{feed_title}] {title}"

    full_name = f"[{feed_title}] {title}"
    safe = "".join(c for c in full_name[:120] if c.isalnum() or c in " -_.,'[]():!#") or "episode"
    
    with tempfile.TemporaryDirectory() as tmp:
        try:
            enclosures = entry.get("enclosures", [])
            if not enclosures:
                send_mail(subject, f"No audio file found.\n{link}")
                return
            path = download_podcast(enclosures[0]["href"], tmp)

            # מנסה לעלות ל-Google Drive
            try:
                drive_link = upload_to_drive(path, f"{safe}.mp3")
                send_mail(
                    subject,
                    f"הפרק החדש עלה ל-Google Drive בתיקייה '{DRIVE_FOLDER_NAME}':\n\n"
                    f"להאזנה/הורדה: {drive_link}\n\n"
                    f"כותרת: {title}\n"
                    f"קישור מקורי: {link}",
                )
            except Exception as drive_error:
                print(ف"Google Drive upload failed ({drive_error}), saving locally for GitHub Artifact fallback...")
                
                # גיבוי מקומי בגלל נפח/שגיאה בגוגל דרייב
                Path(LOCAL_DOWNLOAD_DIR).mkdir(parents=True, exist_ok=True)
                local_file_path = os.path.join(LOCAL_DOWNLOAD_DIR, f"{safe}.mp3")
                
                # העתקת הקובץ מתיקיית ה-temp לתיקיית הגיבוי המקומית
                import shutil
                shutil.copy(path, local_file_path)
                
                send_mail(
                    subject + " [GitHub Artifact Backup]",
                    f"העלייה ל-Google Drive נכשלה (ייתכן שנגמר המקום):\n{drive_error}\n\n"
                    f"הפרק נשמר בהצלחה בגיבוי המקומי של GitHub Actions (Artifacts)!\n"
                    f"תוכל להיכנס ל-GitHub ולשלוף אותו משם.\n\n"
                    f"כותרת: {title}\n"
                    f"קישור מקורי: {link}",
                )

        except Exception as e:
            send_mail(subject, f"Could not process the episode.\nError: {e}\n{link}")


def main():
    state = load_state()
    for feed_url in FEEDS:
        if not feed_url.strip():
            continue

        parsed = feedparser.parse(feed_url)
        if not parsed.entries:
            send_mail("Feed not working", f"No entries found for:\n{feed_url}\nstatus={parsed.get('status')}")
            continue

        feed_title = parsed.feed.get("title", "Podcast")
        entries = parsed.entries
        ids = [e.get("id") or e.get("link") for e in entries]
        
        if TEST_SEND and entries:
            process_entry(feed_title, entries[0])
            state.setdefault(feed_url, ids)
            continue

        if feed_url not in state:
            state[feed_url] = ids
            continue

        seen = set(state[feed_url])
        for entry, eid in reversed(list(zip(entries, ids))):
            if eid not in seen:
                process_entry(feed_title, entry)
                seen.add(eid)
        state[feed_url] = list(seen)

    save_state(state)


if __name__ == "__main__":
    main()
