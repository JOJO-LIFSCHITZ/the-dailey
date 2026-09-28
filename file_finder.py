import os
import json
import mimetypes
import smtplib
import tempfile
from email.message import EmailMessage
from urllib.parse import quote

import requests

# ===== Settings =====
DRIVE_FOLDER_NAME = "Downloads"
MAX_GB = 5          # refuse to download files bigger than this
RESULTS = 8         # how many search results to email
# ====================

GMAIL_USER = os.environ["GMAIL_USER"]
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"]
TO_EMAIL = os.environ.get("TO_EMAIL") or GMAIL_USER
GDRIVE_CLIENT_ID = os.environ["GDRIVE_CLIENT_ID"]
GDRIVE_CLIENT_SECRET = os.environ["GDRIVE_CLIENT_SECRET"]
GDRIVE_REFRESH_TOKEN = os.environ["GDRIVE_REFRESH_TOKEN"]

ACTION = os.environ.get("ACTION", "search").strip()
TEXT = os.environ.get("TEXT", "").strip()
REPO = os.environ.get("GITHUB_REPOSITORY", "")

UA = {"User-Agent": "Mozilla/5.0 (personal file finder)"}
SKIP_EXT = (".xml", ".sqlite", ".torrent", ".json", ".gz")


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


def upload_to_drive(path, filename):
    token = drive_token()
    folder_id = drive_folder(token)
    mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Type": mime,
    }
    r = requests.post(
        "https://www.googleapis.com/upload/drive/v3/files"
        "?uploadType=resumable&fields=id,webViewLink",
        headers=headers,
        data=json.dumps({"name": filename, "parents": [folder_id]}),
        timeout=60,
    )
    r.raise_for_status()
    with open(path, "rb") as f:
        r2 = requests.put(
            r.headers["Location"],
            data=f,
            headers={"Content-Type": mime},
            timeout=(60, 3600),
        )
    r2.raise_for_status()
    return r2.json().get("webViewLink")
# ----------------------------------


# ---------- Internet Archive ----------
def pick_file(identifier, wanted=None):
    r = requests.get(f"https://archive.org/metadata/{identifier}", headers=UA, timeout=60)
    r.raise_for_status()
    files = r.json().get("files", [])
    if wanted:
        for f in files:
            if f["name"] == wanted:
                return f
        raise ValueError(f"File not found in item: {wanted}")
    cands = [
        f for f in files
        if f.get("source") == "original"
        and f.get("private") != "true"
        and not f["name"].lower().endswith(SKIP_EXT)
        and not f["name"].startswith("__ia_")
    ]
    if not cands:
        raise ValueError("No downloadable file found in this item")
    return max(cands, key=lambda f: int(f.get("size") or 0))


def human(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def search(query):
    r = requests.get(
        "https://archive.org/advancedsearch.php",
        params={
            "q": f"({query}) AND NOT access-restricted-item:true",
            "fl[]": ["identifier", "title", "mediatype"],
            "rows": RESULTS,
            "page": 1,
            "output": "json",
        },
        headers=UA,
        timeout=60,
    )
    r.raise_for_status()
    docs = r.json()["response"]["docs"]
    if not docs:
        send_mail(f"[File Finder] No results: {query}", "Nothing found. Try other words.")
        return

    workflow_url = f"https://github.com/{REPO}/actions/workflows/finder.yml"
    lines = [f"Results for: {query}", ""]
    for i, d in enumerate(docs, 1):
        ident = d["identifier"]
        try:
            f = pick_file(ident)
            info = f"{f['name']} ({human(f.get('size') or 0)})"
        except Exception:
            info = "(could not read file list)"
        lines += [
            f"{i}. {d.get('title', ident)}",
            f"   Type: {d.get('mediatype', '?')}",
            f"   File: {info}",
            f"   Page: https://archive.org/details/{ident}",
            f"   To upload, use this text:  {ident}",
            "",
        ]
    lines += [
        "To approve an upload:",
        f"1. Open {workflow_url}",
        "2. Run workflow -> action: upload -> text: the identifier from above",
        "   (optional: identifier|exact file name, to choose a different file)",
    ]
    send_mail(f"[File Finder] Results: {query}", "\n".join(lines))


def upload(text):
    ident, _, wanted = text.partition("|")
    ident, wanted = ident.strip(), wanted.strip() or None
    f = pick_file(ident, wanted)
    size = int(f.get("size") or 0)
    if size > MAX_GB * 1024**3:
        send_mail(
            f"[File Finder] Too big: {f['name']}",
            f"The file is {human(size)}, above the {MAX_GB} GB limit.\n"
            f"https://archive.org/details/{ident}",
        )
        return

    url = f"https://archive.org/download/{ident}/{quote(f['name'])}"
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "download.bin")
        with requests.get(url, headers=UA, stream=True, timeout=(60, 600)) as r:
            r.raise_for_status()
            with open(path, "wb") as out:
                for chunk in r.iter_content(chunk_size=1024 * 1024):
                    out.write(chunk)
        link = upload_to_drive(path, os.path.basename(f["name"]))

    send_mail(
        f"[File Finder] Uploaded: {f['name']}",
        f"Saved to your Google Drive (folder: {DRIVE_FOLDER_NAME}).\n\n{link}\n\n"
        f"Source: https://archive.org/details/{ident}",
    )


def main():
    if not TEXT:
        raise ValueError("Empty text")
    if ACTION == "search":
        search(TEXT)
    elif ACTION == "upload":
        upload(TEXT)
    else:
        raise ValueError(f"Unknown action: {ACTION}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        try:
            send_mail("[File Finder] Error", f"{ACTION}: {TEXT}\n\nError: {e}")
        finally:
            raise
