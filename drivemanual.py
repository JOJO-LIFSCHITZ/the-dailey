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
      None                      - אין בקשה (התנהגות רגילה)
      ("numbers", start, end)   - מספר ("25") או טווח ("25-35", גם עם – או :)
      ("text", query)           - כל ערך אחר נחשב לטקסט לחיפוש בכותרת
    """
    value = os.environ.get("EPISODE_NUMBER", "").strip()
    if not value:
        return None

    m = re.fullmatch(r"(\d+)\s*(?:[-–—:]\s*(\d+))?",
