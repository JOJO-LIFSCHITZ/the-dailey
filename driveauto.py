import base64
import datetime
import html
import json
import os
import smtplib
import tempfile
import time
from email.message import EmailMessage
from time import mktime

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
    "https://feeds.simplecast.com/qm_9xx0g",
    "https://feeds.simplecast.com/JZSQrle9",
    "https://feeds.megaphone.fm/WWO7410387571",
    "https://feeds.megaphone.fm/RSV1597324942",
    "https://rss2.flightcast.com/xmsftuzjjykcmqwolaqn6mdn",
    "https://www.omnycontent.com/d/playlist/e73c998e-6e60-432f-8610-ae210140c5b1/32f1779e-bc01-4d36-89e6-afcb01070c82/e0c8382f-48d4-42bb-89d5-afcb01075cb4/podcast.rss",
    "https://anchor.fm/s/1007c648c/podcast/rss",
    "https://anchor.fm/s/102ae1cf0/podcast/rss",
    "https://tonyrobbins.libsyn.com/rss",
    "https://feeds.acast.com/public/shows/67587e77c705e441797aff96",
    "https://feeds.megaphone.fm/ESP6921732651",
    "https://feeds.megaphone.fm/the-rich-roll-podcast",
    "https://anchor.fm/s/10d9805f4/podcast/rss",
    "https://podcastfeeds.nbcnews.com/dateline-nbc",
    "https://www.spreaker.com/show/5956723/episodes/feed",
    "https://feeds.megaphone.fm/SIXMSB5088139739",
    "https://feeds.npr.org/510298/podcast.xml",
    "https://feeds.transistor.fm/think-fast-talk-smart-communication-techniques",
    "https://feeds.megaphone.fm/NRD2548999404",
    "https://podcasts.files.bbci.co.uk/p02nq0lx.rss",
    "https://rss.art19.com/against-the-odds",
    "https://feeds.megaphone.fm/FSMI7575968096",
    "https://feeds.megaphone.fm/darknetdiaries",
    "https://thisislow.com/podcast.rss",
    "https://feeds.megaphone.fm/cyberwire-daily-podcast",
    "https://feeds.acast.com/public/shows/cyber",
]

DEFAULT_TO = ""
DRIVE_FOLDER_NAME = "Podcast"
SEND_ERROR_EMAILS = True
MAX_AGE_DAYS = 7  # מעבד רק פרקים מ-7 הימים האחרונים

STATE_FILE = "seen.json"
FOLDER_MIME = "application/vnd.google-apps.folder"

GMAIL_USER = os.environ.get("GMAIL_USER")
GMAIL_APP_PASSWORD = os.environ.get("GMAIL_APP_PASSWORD")
TO_EMAIL = os.environ.get("TO_EMAIL") or DEFAULT_TO
TEST_SEND = os.environ.get("TEST_SEND") == "true"
TEST_MAX_FEEDS = None  # None = במצב בדיקה מעבדים את כל הפידים; מספר = רק הראשונים
USE_GMAIL_API = False  # False = שליחה רק עם סיסמת אפליקציה (SMTP), בלי טוקן

GDRIVE_CLIENT_ID = os.environ.get("GDRIVE_CLIENT_ID")
GDRIVE_CLIENT_SECRET = os.environ.get("GDRIVE_CLIENT_SECRET")
GDRIVE_REFRESH_TOKEN = os.environ.get("GDRIVE_REFRESH_TOKEN")


PENDING_MAILS = []
_TOKEN_INFO_PRINTED = False


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"Error loading state file: {e}")
    return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


# ---------- Email ----------
def send_error_mail(subject, body):
    if not SEND_ERROR_EMAILS or not GMAIL_USER or not GMAIL_APP_PASSWORD or not TO_EMAIL:
        print(f"[error] {subject}: {body}")
        return
    try:
        msg = EmailMessage()
        msg["From"] = GMAIL_USER
        msg["To"] = TO_EMAIL
        msg["Subject"] = subject
        msg.set_content(body)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
            server.send_message(msg)
    except Exception as e:
        print(f"Failed to send error mail: {e}")


def send_download_mail(feed_title, title, download_url, episode_link=""):
    """שולח מייל עם כפתור הורדה ישירה (ללא קובץ מצורף)."""
    if not GMAIL_USER or not GMAIL_APP_PASSWORD or not TO_EMAIL:
        print(f"[mail skipped] {feed_title} - {title}: {download_url}")
        return
    try:
        subject = f"[{feed_title}] {title}"
        msg = EmailMessage()
        msg["From"] = GMAIL_USER
        msg["To"] = TO_EMAIL
        msg["Subject"] = subject

        # גרסת טקסט רגיל (גיבוי)
        msg.set_content(f"{feed_title}\n{title}\n\nלהורדה ישירה:\n{download_url}\n")

        # גרסת HTML עם כפתור
        t = html.escape(title)
        ft = html.escape(feed_title)
        url = html.escape(download_url, quote=True)
        extra = ""
        if episode_link:
            extra = (
                f'<p style="margin-top:18px;font-size:13px;">'
                f'<a href="{html.escape(episode_link, quote=True)}" '
                f'style="color:#888;">לעמוד הפרק המקורי</a></p>'
            )
        body = f"""\
<html>
  <body dir="rtl" style="font-family:Arial,sans-serif;text-align:right;">
    <p style="color:#666;margin:0 0 6px 0;">{ft}</p>
    <h2 style="margin:0 0 18px 0;">{t}</h2>
    <a href="{url}"
       style="background:#1a73e8;color:#ffffff;padding:14px 28px;
              text-decoration:none;border-radius:6px;font-size:16px;
              font-weight:bold;display:inline-block;">
      ⬇ הורדה ישירה
    </a>
    {extra}
  </body>
</html>
"""
        msg.add_alternative(body, subtype="html")

        PENDING_MAILS.append(msg)
    except Exception as e:
        print(f"Failed to build download mail: {e}")


def _open_smtp(use_ssl):
    if use_ssl:
        server = smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60)
    else:
        server = smtplib.SMTP("smtp.gmail.com", 587, timeout=60)
        server.ehlo()
        server.starttls()
        server.ehlo()
    server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
    return server


def _flush_via_gmail_api():
    """שליחה דרך Gmail API (HTTPS) באמצעות אותו OAuth של Drive."""
    try:
        token = drive_token()
    except Exception as e:
        print(f"Gmail API: could not get token: {e}")
        return
    for msg in list(PENDING_MAILS):
        try:
            raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
            r = requests.post(
                "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                headers={"Authorization": f"Bearer {token}"},
                json={"raw": raw},
                timeout=60,
            )
            if r.status_code != 200:
                print(f"Gmail API error {r.status_code}: {r.text[:300]}")
                return
            PENDING_MAILS.remove(msg)
            print(f"Mail sent (API): {msg['Subject']}")
        except Exception as e:
            print(f"Gmail API failed: {e}")
            return


def flush_mails():
    """שולח את כל המיילים הממתינים בחיבור אחד, עם ניסיונות חוזרים."""
    if not PENDING_MAILS:
        return
    if not TO_EMAIL:
        print("TO_EMAIL missing - download mails not sent")
        return

    if USE_GMAIL_API:
        _flush_via_gmail_api()
        if not PENDING_MAILS:
            return

    if not GMAIL_USER or not GMAIL_APP_PASSWORD:
        print("SMTP credentials missing - remaining mails not sent")
        return

    for attempt in range(1, 3):
        if not PENDING_MAILS:
            return
        # מתחלפים בין SSL (465) ל-STARTTLS (587)
        use_ssl = attempt % 2 == 1
        try:
            server = _open_smtp(use_ssl)
            try:
                for msg in list(PENDING_MAILS):
                    server.send_message(msg)
                    PENDING_MAILS.remove(msg)
                    print(f"Mail sent: {msg['Subject']}")
                    time.sleep(2)
            finally:
                try:
                    server.quit()
                except Exception:
                    pass
        except Exception as e:
            print(f"Mail attempt {attempt} failed ({'465' if use_ssl else '587'}): {e}")
            time.sleep(10 * attempt)

    if PENDING_MAILS:
        print(f"Could not send {len(PENDING_MAILS)} mails after retries")


# ---------- Google Drive ----------
def drive_token():
    payload = {
        "client_id": GDRIVE_CLIENT_ID,
        "client_secret": GDRIVE_CLIENT_SECRET,
        "refresh_token": GDRIVE_REFRESH_TOKEN,
        "grant_type": "refresh_token",
    }
    r = requests.post("https://oauth2.googleapis.com/token", data=payload, timeout=60)
    if r.status_code != 200:
        print(f"OAuth Error Response: {r.text}")
    r.raise_for_status()
    data = r.json()
    global _TOKEN_INFO_PRINTED
    if not _TOKEN_INFO_PRINTED:
        _TOKEN_INFO_PRINTED = True
        print(f"Token scopes: {data.get('scope')}")
    return data["access_token"]


def _escape_q(value):
    return value.replace("\\", "\\\\").replace("'", "\\'")


def safe_folder_name(name):
    cleaned = "".join(c for c in name if c not in '/\\<>:"|?*').strip()
    return cleaned[:100] or "Podcast"


def drive_folder(token, name, parent_id=None):
    headers = {"Authorization": f"Bearer {token}"}
    q = f"name='{_escape_q(name)}' and mimeType='{FOLDER_MIME}' and trashed=false"
    if parent_id:
        q += f" and '{parent_id}' in parents"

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

    body = {"name": name, "mimeType": FOLDER_MIME}
    if parent_id:
        body["parents"] = [parent_id]
    r = requests.post(
        "https://www.googleapis.com/drive/v3/files",
        headers=headers,
        json=body,
        timeout=60,
    )
    r.raise_for_status()
    return r.json()["id"]


def list_drive_files(token, query, fields, order_by=None):
    """List every matching Drive file, following pagination."""
    headers = {"Authorization": f"Bearer {token}"}
    files = []
    page_token = None

    while True:
        params = {
            "q": query,
            "fields": f"nextPageToken, files({fields})",
            "pageSize": 1000,
        }
        if order_by:
            params["orderBy"] = order_by
        if page_token:
            params["pageToken"] = page_token

        response = requests.get(
            "https://www.googleapis.com/drive/v3/files",
            headers=headers,
            params=params,
            timeout=60,
        )
        response.raise_for_status()
        data = response.json()
        files.extend(data.get("files", []))
        page_token = data.get("nextPageToken")
        if not page_token:
            break

    return files


def cleanup_old_drive_files(keep_per_podcast=10):
    """Keep the 10 newest files in each podcast folder; delete older extras."""
    try:
        token = drive_token()
        root_id = drive_folder(token, DRIVE_FOLDER_NAME)
        folder_query = (
            f"'{root_id}' in parents and "
            f"mimeType='{FOLDER_MIME}' and trashed=false"
        )
        podcast_folders = list_drive_files(token, folder_query, "id,name")
        headers = {"Authorization": f"Bearer {token}"}

        for folder in podcast_folders:
            folder_id = folder["id"]
            files_query = (
                f"'{folder_id}' in parents and "
                f"mimeType!='{FOLDER_MIME}' and trashed=false"
            )
            files = list_drive_files(
                token,
                files_query,
                "id,name,createdTime",
                order_by="createdTime desc",
            )

            for old_file in files[keep_per_podcast:]:
                response = requests.delete(
                    f"https://www.googleapis.com/drive/v3/files/{old_file['id']}",
                    headers=headers,
                    timeout=60,
                )
                response.raise_for_status()
                print(
                    f"Deleted old file from '{folder.get('name')}': "
                    f"{old_file.get('name')}"
                )

    except Exception as e:
        print(f"Failed to cleanup old Drive files: {e}")


def make_public(token, file_id):
    """מאפשר לכל מי שיש לו את הקישור להוריד (קריאה בלבד)."""
    r = requests.post(
        f"https://www.googleapis.com/drive/v3/files/{file_id}/permissions",
        headers={"Authorization": f"Bearer {token}"},
        json={"role": "reader", "type": "anyone"},
        timeout=60,
    )
    r.raise_for_status()


def direct_download_url(file_id):
    # קישור הורדה ישיר - לא פותח את ממשק Drive
    return (
        "https://drive.usercontent.google.com/download"
        f"?id={file_id}&export=download&confirm=t"
    )


def upload_to_drive(path, filename, show_name):
    """מעלה ל-Drive, פותח שיתוף, ומחזיר קישור הורדה ישיר."""
    token = drive_token()
    root_id = drive_folder(token, DRIVE_FOLDER_NAME)
    show_folder_id = drive_folder(token, safe_folder_name(show_name), root_id)

    # אם קובץ באותו שם כבר קיים בתיקייה - לא מעלים שוב, משתמשים בקיים
    existing = list_drive_files(
        token,
        f"name='{_escape_q(filename)}' and '{show_folder_id}' in parents and trashed=false",
        "id",
    )
    if existing:
        file_id = existing[0]["id"]
        make_public(token, file_id)
        return direct_download_url(file_id)

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Type": "audio/mpeg",
    }
    meta = {"name": filename, "parents": [show_folder_id]}
    r = requests.post(
        "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&fields=id,webViewLink",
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
    file_id = r2.json()["id"]

    make_public(token, file_id)
    return direct_download_url(file_id)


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
    """מעבד פרק אחד. מחזיר True בהצלחה ו-False בכישלון."""
    title = entry.get("title", "New episode")
    link = entry.get("link", "")
    subject = f"[{feed_title}] {title}"
    safe = "".join(c for c in subject[:150] if c.isalnum() or c in " -_.,'[]():!#") or "episode"

    with tempfile.TemporaryDirectory() as tmp:
        try:
            enclosures = entry.get("enclosures", [])
            if not enclosures:
                send_error_mail(subject, f"No audio file found.\n{link}")
                return False
            path = download_podcast(enclosures[0]["href"], tmp)
            dl_url = upload_to_drive(path, f"{safe}.mp3", feed_title)
            print(f"Uploaded: [{feed_title}] {title} -> {dl_url}")
            send_download_mail(feed_title, title, dl_url, link)
            return True
        except Exception as e:
            send_error_mail(subject, f"Could not process the episode.\nError: {e}\n{link}")
            return False


def parse_feed(url):
    """קורא פיד; אם הקריאה קורסת (למשל דחיסה פגומה) מנסה דרך requests בלי דחיסה."""
    try:
        return feedparser.parse(url)
    except Exception as e:
        print(f"feedparser failed for {url}: {e}")
    try:
        r = requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "identity"},
            timeout=60,
        )
        return feedparser.parse(r.content)
    except Exception as e:
        print(f"Fallback fetch failed for {url}: {e}")
        return feedparser.FeedParserDict(entries=[], feed={}, status=None)


def main():
    state = load_state()
    test_count = 0
    cutoff_time = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=MAX_AGE_DAYS)

    for feed_url in FEEDS:
        if not feed_url.strip():
            continue

        parsed = parse_feed(feed_url)
        if not parsed.entries:
            send_error_mail(
                "Feed not working",
                f"No entries found for:\n{feed_url}\nstatus={parsed.get('status')}",
            )
            continue

        feed_title = parsed.feed.get("title", "Podcast")
        entries = parsed.entries
        ids = [e.get("id") or e.get("link") for e in entries]

        if TEST_SEND and entries:
            if TEST_MAX_FEEDS is not None and test_count >= TEST_MAX_FEEDS:
                break
            test_count += 1
            process_entry(feed_title, entries[0])
            state.setdefault(feed_url, ids)
            save_state(state)
            flush_mails()
            continue

        if feed_url not in state:
            # בפעם הראשונה שמוסיפים פיד: מסמנים את כל הפרקים הקיימים כנצפים
            state[feed_url] = ids
            save_state(state)
            continue

        seen = set(state[feed_url])

        # מועמדים: חדש -> ישן, רק מה שלא נראה ובתוך חלון 7 הימים
        candidates = []
        for entry, eid in zip(entries, ids):
            if eid in seen:
                continue
            pub_parsed = entry.get("published_parsed")
            if pub_parsed:
                entry_date = datetime.datetime.fromtimestamp(
                    mktime(pub_parsed), tz=datetime.timezone.utc
                )
                if entry_date < cutoff_time:
                    seen.add(eid)  # ישן מדי, מוותרים
                    continue
            candidates.append((entry, eid))

        # מנסים מהחדש לישן, עוצרים אחרי הצלחה אחת
        for i, (entry, eid) in enumerate(candidates):
            if process_entry(feed_title, entry):
                # מסמנים כנצפה את הפרק שהצליח ואת כל הישנים ממנו.
                # פרקים חדשים יותר שנכשלו נשארים לא-נצפים ויינסו שוב בהרצה הבאה.
                for _, done_id in candidates[i:]:
                    seen.add(done_id)
                break

        state[feed_url] = list(seen)
        save_state(state)  # שמירת מצב לאחר כל פיד
        flush_mails()

    flush_mails()
    if not TEST_SEND:
        cleanup_old_drive_files(keep_per_podcast=10)


if __name__ == "__main__":
    main()
