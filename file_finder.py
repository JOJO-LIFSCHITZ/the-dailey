import os
import json
import math
import mimetypes
import re
import smtplib
import tempfile
from email.message import EmailMessage
from urllib.parse import quote

import requests

# ===== Settings =====
DRIVE_FOLDER_NAME = "Downloads"
MAX_GB = 5          # refuse to download files bigger than this
RESULTS = 8         # how many search results to email
FETCH = 40          # how many candidates to fetch before ranking
# ====================

GMAIL_USER = os.environ["GMAIL_USER"]
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"]
TO_EMAIL = os.environ.get("TO_EMAIL") or GMAIL_USER
GDRIVE_CLIENT_ID = os.environ["GDRIVE_CLIENT_ID"]
GDRIVE_CLIENT_SECRET = os.environ["GDRIVE_CLIENT_SECRET"]
GDRIVE_REFRESH_TOKEN = os.environ["GDRIVE_REFRESH_TOKEN"]

ACTION = os.environ.get("ACTION", "search").strip()
TEXT = os.environ.get("TEXT", "").strip()
MEDIATYPE = os.environ.get("MEDIATYPE", "any").strip()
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


def first(v):
    if isinstance(v, list):
        return v[0] if v else ""
    return v or ""


def ia_query(q, fields):
    r = requests.get(
        "https://archive.org/advancedsearch.php",
        params={"q": q, "fl[]": fields, "rows": FETCH, "page": 1, "output": "json"},
        headers=UA,
        timeout=60,
    )
    r.raise_for_status()
    return r.json()["response"]["docs"]


def rank(docs, words, phrase):
    def score(d):
        title = str(first(d.get("title"))).lower()
        creator = str(first(d.get("creator"))).lower()
        sc = 0.0
        if phrase in title:
            sc += 100
        sc += 10 * sum(1 for w in words if w in title)
        sc += 3 * sum(1 for w in words if w in creator)
        try:
            sc += 5 * math.log10(int(first(d.get("downloads")) or 0) + 1)
        except ValueError:
            pass
        return sc

    return sorted(docs, key=score, reverse=True)


def search(query, mediatype="any"):
    clean = re.sub(r"[^\w\s\-\.']", " ", query, flags=re.UNICODE)
    words = [w.lower() for w in clean.split()]
    if not words:
        raise ValueError("Empty search")
    phrase = " ".join(words)
    terms = " AND ".join(words)

    extra = " AND NOT access-restricted-item:true"
    if mediatype and mediatype != "any":
        extra = f" AND mediatype:{mediatype}" + extra

    fields = ["identifier", "title", "creator", "mediatype", "downloads", "year"]
    docs = []
    # 1) title/creator match first, then any-field match
    try:
        docs = ia_query(
            f'(title:("{phrase}")^10 OR creator:("{phrase}")^5 OR ({terms}))' + extra,
            fields,
        )
    except Exception as e:
        print(f"Advanced query failed: {e}")
    # 2) fallback: simple query
    if not docs:
        docs = ia_query(f"({terms})" + extra, fields)

    if not docs:
        send_mail(
            f"[File Finder] No results: {query}",
            "Nothing found. Tips: use English, fewer words, or change the type to 'any'.",
        )
        return

    docs = rank(docs, words, phrase)[:RESULTS]

    workflow_url = f"https://github.com/{REPO}/actions/workflows/finder.yml"
    lines = [f"Results for: {query}  (type: {mediatype})", ""]
    for i, d in enumerate(docs, 1):
        ident = d["identifier"]
        try:
            f = pick_file(ident)
            info = f"{f['name']} ({human(f.get('size') or 0)})"
        except Exception:
            info = "(could not read file list)"
        by = first(d.get("creator"))
        lines += [
            f"{i}. {first(d.get('title')) or ident}" + (f" - {by}" if by else ""),
            f"   Type: {d.get('mediatype', '?')}   Year: {first(d.get('year')) or '?'}"
            f"   Downloads: {first(d.get('downloads')) or '?'}",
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
        search(TEXT, MEDIATYPE)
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
