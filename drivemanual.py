import json
import os
import re
import tempfile
from time import mktime, strftime

import feedparser
import requests

# ===== הגדרות =====
DRIVE_FOLDER_NAME = "temp pod"   # התיקייה הראשית
STATE_FILE = "manual_seen.json"

ALLOWED_COUNTS = (5, 10, 15, 20, 30, 40, 100)
DEFAULT_COUNT = 5
SETTINGS_KEY = "__settings__"  # מפתח שמור בקובץ המצב לשמירת ההגדרות
MAX_RANGE = 100                # מגבלת בטיחות לגודל טווח / מספר תוצאות חיפוש

GDRIVE_CLIENT_ID = os.environ.get("GDRIVE_CLIENT_ID")
GDRIVE_CLIENT_SECRET = os.environ.get("GDRIVE_CLIENT_SECRET")
GDRIVE_REFRESH_TOKEN = os.environ.get("GDRIVE_REFRESH_TOKEN")

# מספר פרק בתחילת כותרת: "Episode 266: ...", "Ep. 54: ...", "#12 ...", "109. ..."
_TITLE_PREFIXED = re.compile(r"^\W*(?:episode|ep\.?|#)\s*(\d+)\b", re.IGNORECASE)
_TITLE_BARE = re.compile(r"^\W*(\d+)\s*[.:)\-–—]")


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


# ---------- בחירת פרק ספציפי / טווח / טקסט ----------
def get_requested_episodes():
    """
    קורא את EPISODE_NUMBER ומחזיר אחד מאלה:
      None                       - אין בקשה (התנהגות רגילה)
      ("numbers", start, end)    - מספר ("25") או טווח ("25-35", גם עם – או :)
      ("text", query)            - כל ערך אחר נחשב לטקסט לחיפוש בכותרת
    """
    value = os.environ.get("EPISODE_NUMBER", "").strip()
    if not value:
        return None

    # תיקון: הוספת , value לסגירת ה-re.fullmatch
    m = re.fullmatch(r"(\d+)\s*(?:[-–—:]\s*(\d+))?", value)
    if not m:
        return ("text", value)

    start = int(m.group(1))
    end = int(m.group(2)) if m.group(2) else start
    if start > end:
        start, end = end, start
    if start < 1:
        print(f"ערך לא תקין ב-EPISODE_NUMBER: {value}. מתעלם ממנו.")
        return None
    if end - start + 1 > MAX_RANGE:
        end = start + MAX_RANGE - 1
        print(f"הטווח ארוך מדי. מוגבל ל-{MAX_RANGE} פרקים ({start}-{end}).")
    return ("numbers", start, end)


def entry_numbers(entry):
    """כל המספרים שכתובים בפיד עבור הפרק: תג itunes:episode ומספר בתחילת הכותרת."""
    numbers = set()

    tag = str(entry.get("itunes_episode", "")).strip()
    if tag.isdigit():
        numbers.add(int(tag))

    title = entry.get("title", "") or ""
    for pattern in (_TITLE_PREFIXED, _TITLE_BARE):
        m = pattern.match(title)
        if m:
            numbers.add(int(m.group(1)))
            break

    return numbers


def oldest_first(entries):
    """רשימת הפרקים מהישן לחדש (לפי תאריך פרסום; אם חסר תאריך - הפוך מסדר הפיד)."""
    if entries and all(e.get("published_parsed") for e in entries):
        return sorted(entries, key=lambda e: mktime(e["published_parsed"]))
    return list(reversed(entries))


def entry_id(entry):
    eid = entry.get("id") or entry.get("link")
    if not eid and entry.get("enclosures"):
        eid = entry.enclosures[0].get("href")
    return eid


def select_by_numbers(entries, start, end):
    """
    בחירה לפי מספר/טווח. מחזיר רשימת (eid, entry) מהישן לחדש.
    - אם בפיד יש פרקים עם מספר כתוב (תג או כותרת): מתאים לפי המספר הכתוב בלבד.
    - אם אין בפיד אף מספר: סופר לפי מיקום, כשהפרק הכי ישן הוא 1.
    """
    ordered = oldest_first(entries)
    feed_has_numbers = any(entry_numbers(e) for e in ordered)

    if feed_has_numbers:
        print("בפיד יש מספרי פרקים כתובים - מחפש לפי המספר הכתוב.")
    else:
        print("בפיד אין מספרי פרקים כתובים - סופר לפי מיקום (הפרק הכי ישן = 1).")

    chosen = []   # אינדקסים בתוך ordered
    for number in range(start, end + 1):
        if feed_has_numbers:
            idxs = [i for i, e in enumerate(ordered) if number in entry_numbers(e)]
        else:
            idxs = [number - 1] if 1 <= number <= len(ordered) else []

        if not idxs:
            print(f"פרק מספר {number} לא נמצא.")
            continue
        if len(idxs) > 1:
            print(f"שים לב: למספר {number} יש {len(idxs)} פרקים (למשל עונות שונות). מוריד את כולם.")
        for idx in idxs:
            if idx in chosen:
                continue
            if not ordered[idx].get("enclosures"):
                print(f"בפרק מספר {number} אין קובץ שמע.")
                continue
            chosen.append(idx)

    chosen.sort()
    return [(entry_id(ordered[i]), ordered[i]) for i in chosen]


def _norm(text):
    return re.sub(r"\s+", " ", text or "").strip().lower()


def select_by_text(entries, query):
    """בחירה לפי טקסט שמופיע בכותרת (לא רגיש לאותיות גדולות/קטנות). מהישן לחדש."""
    q = _norm(query)
    ordered = oldest_first(entries)
    matches = [
        e for e in ordered
        if q in _norm(e.get("title", "")) and e.get("enclosures")
    ]

    if len(matches) > MAX_RANGE:
        print(f"נמצאו {len(matches)} תוצאות. מוגבל ל-{MAX_RANGE} הראשונות.")
        matches = matches[:MAX_RANGE]

    print(f"חיפוש הטקסט '{query}' בכותרות: נמצאו {len(matches)} פרקים:")
    for e in matches:
        print(f"    - {e.get('title', '')}")

    return [(entry_id(e), e) for e in matches]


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


def _escape_query(value):
    """בריחה לערך בתוך שאילתת Drive (שמות עם גרש וכו')."""
    return value.replace("\\", "\\\\").replace("'", "\\'")


def drive_folder(token, folder_name, parent_id=None):
    """מחזיר מזהה תיקייה לפי שם (ובתוך תיקיית אב אם ניתנה). יוצר אם לא קיימת."""
    headers = {"Authorization": f"Bearer {token}"}
    q = (
        f"name='{_escape_query(folder_name)}' and "
        "mimeType='application/vnd.google-apps.folder' and trashed=false"
    )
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

    body = {"name": folder_name, "mimeType": "application/vnd.google-apps.folder"}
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


def upload_to_drive(path, filename, show_name, mime="audio/mpeg"):
    """מעלה ל: temp pod / <שם התוכנית> / <שם הפרק>"""
    token = drive_token()
    root_id = drive_folder(token, DRIVE_FOLDER_NAME)
    show_id = drive_folder(token, show_name, parent_id=root_id)

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Type": mime,
    }
    meta = {"name": filename, "parents": [show_id]}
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
            headers={"Content-Type": mime},
            timeout=900,
        )
    r2.raise_for_status()
    return r2.json().get("webViewLink")


# --------------------------------------

def build_episode_list(entries):
    """טקסט של רשימת הפרקים, מהישן לחדש: מספר, תאריך, כותרת."""
    ordered = oldest_first(entries)
    feed_has_numbers = any(entry_numbers(e) for e in ordered)

    lines = []
    if feed_has_numbers:
        lines.append("המספרים הם המספרים הכתובים בפיד. '-' = אין מספר (להוריד לפי טקסט מהכותרת).")
    else:
        lines.append("בפיד אין מספרים כתובים. הפרקים ממוספרים לפי סדר, הפרק הכי ישן = 1.")
    lines.append(f"סה\"כ {len(ordered)} פרקים. פורמט: מספר | תאריך | כותרת")
    lines.append("")

    for pos, e in enumerate(ordered, start=1):
        if feed_has_numbers:
            nums = sorted(entry_numbers(e))
            label = "/".join(str(n) for n in nums) if nums else "-"
        else:
            label = str(pos)
        date = strftime("%Y-%m-%d", e["published_parsed"]) if e.get("published_parsed") else "????-??-??"
        lines.append(f"{label} | {date} | {e.get('title', '')}")

    return "\n".join(lines) + "\n"


def upload_episode_list(entries, show_folder_name):
    text = build_episode_list(entries)
    print(text)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "episodes_list.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        link = upload_to_drive(
            path, f"{show_folder_name} - episodes list.txt", show_folder_name, mime="text/plain"
        )
    print(f"[V] רשימת הפרקים הועלתה ל-Google Drive: {link}")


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

    requested = get_requested_episodes()

    # רשימת הפרקים שכבר הורדו (הזיכרון נשמר כמו קודם)
    seen = set(state.get(rss_url, []))

    print(f"\nקורא את ה-RSS: {rss_url}")
    parsed = feedparser.parse(rss_url)
    if not parsed.entries:
        print("לא נמצאו פרקים בפיד.")
        return

    feed_title = parsed.feed.get("title", "Podcast")
    show_folder_name = sanitize_filename(feed_title) or "Podcast"
    print(f"שם הפודקאסט: {feed_title}")

    entries = parsed.entries

    # מצב "רשימה בלבד": יוצר TXT עם כל הפרקים ולא מוריד שום פרק
    if os.environ.get("LIST_ONLY", "").strip().lower() == "true":
        upload_episode_list(entries, show_folder_name)
        return

    if requested is not None:
        # ---- פרק ספציפי / טווח / טקסט: מוריד גם אם כבר הורד בעבר ----
        if requested[0] == "numbers":
            _, start, end = requested
            label = f"פרק {start}" if start == end else f"פרקים {start}-{end}"
            to_process = select_by_numbers(entries, start, end)
        else:
            _, query = requested
            label = f"חיפוש '{query}'"
            to_process = select_by_text(entries, query)

        if not to_process:
            print("לא נמצא אף פרק מתאים להורדה.")
            return
        print(
            f"\nמוריד {label}: {len(to_process)} פרקים יועלו "
            f"אל '{DRIVE_FOLDER_NAME}/{show_folder_name}' ב-Google Drive...\n"
        )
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
            f"נמצאו {len(unseen_entries)} פרקים שלא הורדו. מוריד ומעלה את {len(to_process)} הפרקים הבאים "
            f"אל '{DRIVE_FOLDER_NAME}/{show_folder_name}' ב-Google Drive...\n"
        )

    for eid, entry in to_process:
        title = entry.get("title", "New episode")
        print(f"[+] מעבד: {title}")

        enclosures = entry.get("enclosures", [])
        if not enclosures:
            print(f"[-] לא נמצא קובץ שמע עבור: {title}")
            continue

        audio_url = enclosures[0].get("href")
        episode_filename = sanitize_filename(title)

        with tempfile.TemporaryDirectory() as tmp:
            try:
                mp3_path = download_podcast(audio_url, tmp)
                drive_link = upload_to_drive(
                    mp3_path, f"{episode_filename}.mp3", show_folder_name
                )
                print(f"[V] הועלה בהצלחה ל-Google Drive: {drive_link}\n")

                if eid:
                    seen.add(eid)
                    state[rss_url] = list(seen)
                    save_state(state)

            except Exception as e:
                print(f"[-] שגיאה בעיבוד הפרק {title}: {e}\n")


if __name__ == "__main__":
    process_manual_download()
