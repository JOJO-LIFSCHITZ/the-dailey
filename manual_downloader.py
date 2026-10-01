import json
import os
import re
import tempfile
import feedparser
import requests

# ===== הגדרות =====
DRIVE_FOLDER_NAME = "temp pod"
STATE_FILE = "manual_seen.json"

ALLOWED_COUNTS = (5, 10, 15, 20, 30, 40, 100)
DEFAULT_COUNT = 5
SETTINGS_KEY = "__settings__"  # מפתח שמור בקובץ המצב לשמירת ההגדרות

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


def choose_episode_count(state):
    """בחירת כמות פרקים. הבחירה האחרונה נשמרת כברירת מחדל."""
    saved = state.get(SETTINGS_KEY, {}).get("episodes_per_run", DEFAULT_COUNT)
    if saved not in ALLOWED_COUNTS:
        saved = DEFAULT_COUNT

    # אפשר לקבוע גם דרך משתנה סביבה (שימושי בהרצה אוטומטית)
    env_value = os.environ.get("EPISODES_PER_RUN", "").strip()
    if env_value:
        if env_value.isdigit() and int(env_value) in ALLOWED_COUNTS:
            return int(env_value)
        print(f"ערך לא תקין ב-EPISODES_PER_RUN: {env_value}. משתמש בברירת המחדל ({saved}).")
        return saved

    options = " / ".join(str(n) for n in ALLOWED_COUNTS)
    try:
        raw = input(f"כמה פרקים להוריד? ({options}) [ברירת מחדל: {saved}]: ").strip()
    except EOFError:
        return saved

    if not raw:
        return saved
    if raw.isdigit() and int(raw) in ALLOWED_COUNTS:
        return int(raw)

    print(f"בחירה לא תקינה. משתמש בברירת המחדל ({saved}).")
    return saved


# ---------- בחירת פרק ספציפי ----------
def get_requested_episode_number():
    value = os.environ.get("EPISODE_NUMBER", "").strip()
    if not value:
        return None
    if value.isdigit() and int(value) > 0:
        return int(value)
    print(f"ערך לא תקין ב-EPISODE_NUMBER: {value}. מתעלם ממנו.")
    return None


def find_entry_index(entries, number):
    """אינדקס פרק לפי מספר: קודם itunes:episode, אחר כך מיקום מהפרק הישן ביותר."""
    for i, entry in enumerate(entries):
        if str(entry.get("itunes_episode", "")).strip() == str(number):
            return i
    if 1 <= number <= len(entries):
        return len(entries) - number  # הפיד ממוין מהחדש לישן
    return None


def entry_id(entry):
    eid = entry.get("id") or entry.get("link")
    if not eid and entry.get("enclosures"):
        eid = entry.enclosures[0].get("href")
    return eid


# ---------- Google Drive API ----------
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


def drive_folder(token, folder_name=DRIVE_FOLDER_NAME):
    headers = {"Authorization": f"Bearer {token}"}
    q = (
        f"name='{folder_name}' and "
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
        json={"name": folder_name, "mimeType": "application/vnd.google-apps.folder"},
        timeout=60,
    )
    r.raise_for_status()
    return r.json()["id"]


def upload_to_drive(path, filename):
    token = drive_token()
    folder_id = drive_folder(token, DRIVE_FOLDER_NAME)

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


# --------------------------------------

def sanitize_filename(name):
    return re.sub(r'[\\/*?:"<>|]', "", name).strip() or "podcast_episode"


def download_podcast(url, folder):
    path = os.path.join(folder, "temp_episode.mp3")
    headers = {"User-Agent": "Mozilla/5.0"}
    with requests.get(url, headers=headers, stream=True, timeout=180) as r:
        r.raise_for_status()
        with open(path, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 256):
                f.write(chunk)
    return path


def process_manual_download():
    rss_url = os.environ.get("RSS_URL")
    if not rss_url:
        rss_url = input("הכנס כתובת RSS: ").strip()

    if not rss_url:
        print("לא הוכנסה כתובת RSS.")
        return

    state = load_state()

    # בחירת כמות הפרקים ושמירתה לפעם הבאה
    episodes_per_run = choose_episode_count(state)
    state[SETTINGS_KEY] = {"episodes_per_run": episodes_per_run}
    save_state(state)

    requested_number = get_requested_episode_number()

    # רשימת הפרקים שכבר הורדו (הזיכרון נשמר כמו קודם)
    seen = set(state.get(rss_url, []))

    print(f"\nקורא את ה-RSS: {rss_url}")
    parsed = feedparser.parse(rss_url)
    if not parsed.entries:
        print("לא נמצאו פרקים בפיד.")
        return

    feed_title = parsed.feed.get("title", "Podcast")
    print(f"שם הפודקאסט: {feed_title}")

    entries = parsed.entries

    if requested_number is not None:
        # ---- פרק ספציפי: מוריד גם אם כבר הורד בעבר ----
        idx = find_entry_index(entries, requested_number)
        if idx is None or not entries[idx].get("enclosures"):
            print(f"פרק מספר {requested_number} לא נמצא. מוריד את הפרק החדש ביותר.")
            idx = next((i for i, e in enumerate(entries) if e.get("enclosures")), None)
        else:
            print(f"מוריד פרק מספר {requested_number}.")

        if idx is None:
            print("לא נמצא אף פרק עם קובץ שמע.")
            return

        entry = entries[idx]
        to_process = [(entry_id(entry), entry)]
        print(f"מעלה לתיקייה '{DRIVE_FOLDER_NAME}' ב-Google Drive...\n")

    else:
        # ---- התנהגות רגילה: הפרקים החדשים שעוד לא הורדו ----
        unseen_entries = []
        for entry in entries:
            eid = entry_id(entry)
            if eid and eid not in seen:
                unseen_entries.append((eid, entry))

        to_process = unseen_entries[:episodes_per_run]
        if not to_process:
            print("כל הפרקים הזמינים בפיד כבר הורדו בעבר!")
            return

        print(
            f"נמצאו {len(unseen_entries)} פרקים שלא הורדו. מוריד ומעלה את {len(to_process)} הפרקים הבאים לתיקייה '{DRIVE_FOLDER_NAME}' ב-Google Drive...\n"
        )

    for eid, entry in to_process:
        title = entry.get("title", "New episode")
        print(f"[+] מעבד: {title}")

        enclosures = entry.get("enclosures", [])
        if not enclosures:
            print(f"[-] לא נמצא קובץ שמע עבור: {title}")
            continue

        audio_url = enclosures[0].get("href")
        safe_title = sanitize_filename(f"[{feed_title}] {title}")

        with tempfile.TemporaryDirectory() as tmp:
            try:
                mp3_path = download_podcast(audio_url, tmp)
                drive_link = upload_to_drive(mp3_path, f"{safe_title}.mp3")
                print(f"[V] הועלה בהצלחה ל-Google Drive: {drive_link}\n")

                if eid:
                    seen.add(eid)
                    state[rss_url] = list(seen)
                    save_state(state)

            except Exception as e:
                print(f"[-] שגיאה בעיבוד הפרק {title}: {e}\n")


if __name__ == "__main__":
    process_manual_download()
