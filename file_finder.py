import os
import json
import math
import mimetypes
import re
import smtplib
import tempfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage
from urllib.parse import quote

import requests

# ===== Settings =====
DRIVE_FOLDER_NAME = "Downloads"
MAX_GB = 5          # refuse to download files bigger than this
RESULTS = 20        # how many results to put in one email
PER_SOURCE = 10     # how many results to take from each source
FETCH = 40          # Internet Archive: candidates to fetch before ranking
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

UA = {"User-Agent": "PersonalFileFinder/1.0 (personal, non-commercial use)"}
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


def get_json(url, params=None, headers=None):
    r = requests.get(url, params=params, headers=headers or UA, timeout=60)
    r.raise_for_status()
    return r.json()


def human(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def first(v):
    if isinstance(v, list):
        return v[0] if v else ""
    return v or ""


def safe_name(s, limit=80):
    return re.sub(r'[\\/:*?"<>|\r\n]+', "_", s).strip()[:limit] or "file"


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


# ================= SEARCH: one function per source =================
# Each returns a list of dicts:
#   source, title, by, meta, file, page, uploads (list of upload texts)

# ---- Internet Archive ----
def pick_file(identifier, wanted=None):
    data = get_json(f"https://archive.org/metadata/{identifier}")
    files = data.get("files", [])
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


def ia_query(q, fields):
    data = get_json(
        "https://archive.org/advancedsearch.php",
        params={"q": q, "fl[]": fields, "rows": FETCH, "page": 1, "output": "json"},
    )
    return data["response"]["docs"]


def ia_rank(docs, words, phrase):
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


def search_ia(query, kind, words, n):
    phrase = " ".join(words)
    terms = " AND ".join(words)
    extra = " AND NOT access-restricted-item:true"
    if kind != "any":
        extra = f" AND mediatype:{kind}" + extra
    fields = ["identifier", "title", "creator", "mediatype", "downloads", "year", "licenseurl"]

    docs = []
    try:
        docs = ia_query(
            f'(title:("{phrase}")^10 OR creator:("{phrase}")^5 OR ({terms}))' + extra,
            fields,
        )
    except Exception as e:
        print(f"IA advanced query failed: {e}")
    if not docs:
        docs = ia_query(f"({terms})" + extra, fields)

    out = []
    for d in ia_rank(docs, words, phrase)[:n]:
        ident = d["identifier"]
        try:
            f = pick_file(ident)
            fileinfo = f"{f['name']} ({human(f.get('size'))})"
        except Exception:
            fileinfo = "(could not read file list)"
        lic = first(d.get("licenseurl"))
        out.append({
            "source": "Internet Archive",
            "title": first(d.get("title")) or ident,
            "by": first(d.get("creator")),
            "meta": f"{d.get('mediatype', '?')}, {first(d.get('year')) or '?'}, "
                    f"downloads: {first(d.get('downloads')) or '?'}"
                    + (f", license: {lic}" if lic else ""),
            "file": fileinfo,
            "page": f"https://archive.org/details/{ident}",
            "uploads": [f"ia:{ident}"],
        })
    return out


# ---- Wikimedia Commons ----
def search_commons(query, kind, words, n):
    ft = {"image": " filetype:bitmap", "audio": " filetype:audio", "movies": " filetype:video"}
    data = get_json(
        "https://commons.wikimedia.org/w/api.php",
        params={
            "action": "query",
            "generator": "search",
            "gsrnamespace": 6,
            "gsrlimit": n,
            "gsrsearch": query + ft.get(kind, ""),
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata",
            "format": "json",
        },
    )
    pages = sorted(data.get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
    out = []
    for p in pages[:n]:
        ii = (p.get("imageinfo") or [{}])[0]
        if not ii.get("url"):
            continue
        lic = ii.get("extmetadata", {}).get("LicenseShortName", {}).get("value", "")
        name = p["title"].split(":", 1)[-1]
        out.append({
            "source": "Wikimedia Commons",
            "title": name,
            "by": "",
            "meta": f"{ii.get('mime', '?')}" + (f", license: {lic}" if lic else ""),
            "file": f"{name} ({human(ii.get('size'))})",
            "page": ii.get("descriptionurl", ""),
            "uploads": [f"commons:{p['title']}"],
        })
    return out


# ---- Project Gutenberg (via the Gutendex API) ----
def search_gutenberg(query, kind, words, n):
    data = get_json("https://gutendex.com/books/", params={"search": query})
    out = []
    for b in data.get("results", [])[:n]:
        authors = ", ".join(a["name"] for a in b.get("authors", [])[:2])
        langs = ",".join(b.get("languages", []))
        out.append({
            "source": "Project Gutenberg",
            "title": b["title"],
            "by": authors,
            "meta": f"book, language: {langs}, downloads: {b.get('download_count', '?')}, "
                    "license: public domain (US)",
            "file": "",
            "page": f"https://www.gutenberg.org/ebooks/{b['id']}",
            "uploads": [f"gutenberg:{b['id']}"],
        })
    return out


# ---- Openverse (Creative Commons images and audio) ----
def search_openverse(query, kind, words, n):
    eps = {"image": ["images"], "audio": ["audio"]}.get(kind, ["images", "audio"])
    per = max(1, n // len(eps))
    out = []
    for ep in eps:
        typ = "image" if ep == "images" else "audio"
        data = get_json(f"https://api.openverse.org/v1/{ep}/", params={"q": query, "page_size": per})
        for r in data.get("results", []):
            lic = f"{r.get('license', '')} {r.get('license_version', '')}".strip().upper()
            out.append({
                "source": "Openverse",
                "title": r.get("title") or r["id"],
                "by": r.get("creator") or "",
                "meta": f"{typ}, {r.get('filetype') or '?'}, license: CC {lic}",
                "file": "",
                "page": r.get("foreign_landing_url") or r.get("url", ""),
                "uploads": [f"openverse:{typ}:{r['id']}"],
            })
    return out


# ---- arXiv (scientific papers) ----
def search_arxiv(query, kind, words, n):
    r = requests.get(
        "https://export.arxiv.org/api/query",
        params={"search_query": " AND ".join(f"all:{w}" for w in words), "max_results": n},
        headers=UA,
        timeout=60,
    )
    r.raise_for_status()
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out = []
    for e in ET.fromstring(r.content).findall("a:entry", ns):
        abs_url = e.findtext("a:id", "", ns)
        if "/abs/" not in abs_url:
            continue
        aid = re.sub(r"v\d+$", "", abs_url.split("/abs/", 1)[1])
        title = " ".join((e.findtext("a:title", "", ns) or "").split())
        authors = ", ".join(a.findtext("a:name", "", ns) for a in e.findall("a:author", ns)[:3])
        year = (e.findtext("a:published", "", ns) or "")[:4]
        out.append({
            "source": "arXiv",
            "title": title,
            "by": authors,
            "meta": f"paper (PDF), {year}",
            "file": f"arXiv-{aid.replace('/', '_')}.pdf",
            "page": f"https://arxiv.org/abs/{aid}",
            "uploads": [f"arxiv:{aid}"],
        })
    return out


# ---- GitHub Releases (open-source software) ----
def gh_headers():
    h = dict(UA)
    h["Accept"] = "application/vnd.github+json"
    tok = os.environ.get("GH_TOKEN")
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    return h


def search_github(query, kind, words, n):
    data = get_json(
        "https://api.github.com/search/repositories",
        params={"q": query, "sort": "stars", "per_page": n},
        headers=gh_headers(),
    )
    repos = data.get("items", [])

    def latest(repo):
        rr = requests.get(
            f"https://api.github.com/repos/{repo['full_name']}/releases/latest",
            headers=gh_headers(),
            timeout=60,
        )
        return rr.json() if rr.status_code == 200 else None

    with ThreadPoolExecutor(max_workers=5) as ex:
        rels = list(ex.map(latest, repos))

    junk = (".sha256", ".sha512", ".md5", ".asc", ".sig", ".txt", ".sbom", ".json", ".pem")
    out = []
    for repo, rel in zip(repos, rels):
        if not rel:
            continue
        assets = [a for a in rel.get("assets", []) if not a["name"].lower().endswith(junk)]
        if not assets:
            continue
        assets.sort(key=lambda a: a.get("size", 0), reverse=True)
        top = assets[:3]
        lic = (repo.get("license") or {}).get("spdx_id") or "?"
        out.append({
            "source": "GitHub Releases",
            "title": repo["full_name"],
            "by": (repo.get("description") or "")[:80],
            "meta": f"software, {rel.get('tag_name', '')}, stars: {repo.get('stargazers_count')}, "
                    f"license: {lic}",
            "file": "; ".join(f"{a['name']} ({human(a.get('size'))})" for a in top),
            "page": repo["html_url"],
            "uploads": [f"github:{repo['full_name']}|{a['name']}" for a in top],
        })
    return out


SEARCHERS = {
    "ia": search_ia,
    "commons": search_commons,
    "gutenberg": search_gutenberg,
    "openverse": search_openverse,
    "arxiv": search_arxiv,
    "github": search_github,
}

SOURCES_BY_KIND = {
    "any": ["ia", "commons", "gutenberg", "openverse", "arxiv", "github"],
    "texts": ["ia", "gutenberg", "arxiv"],
    "audio": ["ia", "commons", "openverse"],
    "movies": ["ia", "commons"],
    "software": ["ia", "github"],
    "image": ["ia", "commons", "openverse"],
    "data": ["ia"],
}


def interleave(lists, limit):
    """Take one result from each source in turn, so all sources are represented."""
    out, i = [], 0
    while len(out) < limit and any(i < len(l) for l in lists):
        for l in lists:
            if i < len(l) and len(out) < limit:
                out.append(l[i])
        i += 1
    return out


def search(query, kind="any"):
    clean = re.sub(r"[^\w\s\-\.']", " ", query, flags=re.UNICODE)
    words = [w.lower() for w in clean.split()]
    if not words:
        raise ValueError("Empty search")
    phrase = " ".join(words)

    names = SOURCES_BY_KIND.get(kind, SOURCES_BY_KIND["any"])
    results, errors = {}, []
    with ThreadPoolExecutor(max_workers=len(names)) as ex:
        futs = {n: ex.submit(SEARCHERS[n], phrase, kind, words, PER_SOURCE) for n in names}
        for n, fut in futs.items():
            try:
                results[n] = fut.result()
            except Exception as e:
                results[n] = []
                errors.append(f"{n}: {e}")

    merged = interleave([results[n] for n in names], RESULTS)
    footer = []
    if errors:
        footer = ["", "Some sources failed (the rest still worked):"] + [f"  - {e}" for e in errors]

    if not merged:
        send_mail(
            f"[File Finder] No results: {query}",
            "Nothing found. Tips: use English, fewer words, or change the type to 'any'."
            + "\n".join([""] + footer),
        )
        return

    workflow_url = f"https://github.com/{REPO}/actions/workflows/finder.yml"
    lines = [f"Results for: {query}  (type: {kind}, {len(merged)} results)", ""]
    for i, d in enumerate(merged, 1):
        lines.append(f"{i}. [{d['source']}] {d['title']}" + (f" - {d['by']}" if d["by"] else ""))
        lines.append(f"   {d['meta']}")
        if d["file"]:
            lines.append(f"   File: {d['file']}")
        lines.append(f"   Page: {d['page']}")
        for u in d["uploads"]:
            lines.append(f"   To upload, use this text:  {u}")
        lines.append("")
    lines += [
        "To approve an upload:",
        f"1. Open {workflow_url}",
        "2. Run workflow -> action: upload -> text: copy one 'use this text' line from above",
    ] + footer
    send_mail(f"[File Finder] Results: {query}", "\n".join(lines))


# ================= UPLOAD: one resolver per source =================
# Each returns: url, filename, size (0 if unknown), page

def resolve_ia(rest):
    ident, _, wanted = rest.partition("|")
    ident = ident.strip()
    f = pick_file(ident, wanted.strip() or None)
    return {
        "url": f"https://archive.org/download/{ident}/{quote(f['name'])}",
        "filename": os.path.basename(f["name"]),
        "size": int(f.get("size") or 0),
        "page": f"https://archive.org/details/{ident}",
    }


def resolve_commons(rest):
    data = get_json(
        "https://commons.wikimedia.org/w/api.php",
        params={
            "action": "query", "titles": rest, "prop": "imageinfo",
            "iiprop": "url|size", "format": "json",
        },
    )
    page = next(iter(data.get("query", {}).get("pages", {}).values()), {})
    ii = (page.get("imageinfo") or [{}])[0]
    if not ii.get("url"):
        raise ValueError(f"File not found on Commons: {rest}")
    return {
        "url": ii["url"],
        "filename": safe_name(rest.split(":", 1)[-1]),
        "size": int(ii.get("size") or 0),
        "page": f"https://commons.wikimedia.org/wiki/{quote(rest.replace(' ', '_'))}",
    }


def resolve_gutenberg(rest):
    b = get_json(f"https://gutendex.com/books/{rest.strip()}")
    fm = b.get("formats", {})
    url, ext = fm.get("application/epub+zip"), ".epub"
    if not url:
        url = next((v for k, v in fm.items() if k.startswith("text/plain")), None)
        ext = ".txt"
    if not url:
        raise ValueError("No epub or text format for this book")
    return {
        "url": url,
        "filename": safe_name(b["title"]) + ext,
        "size": 0,
        "page": f"https://www.gutenberg.org/ebooks/{b['id']}",
    }


def resolve_openverse(rest):
    typ, _, uid = rest.partition(":")
    ep = "images" if typ == "image" else "audio"
    r = get_json(f"https://api.openverse.org/v1/{ep}/{uid.strip()}/")
    url = r["url"]
    ext = r.get("filetype") or url.rsplit(".", 1)[-1][:5]
    return {
        "url": url,
        "filename": safe_name(r.get("title") or uid) + "." + ext,
        "size": 0,
        "page": r.get("foreign_landing_url") or url,
    }


def resolve_arxiv(rest):
    aid = rest.strip()
    return {
        "url": f"https://arxiv.org/pdf/{aid}",
        "filename": f"arXiv-{aid.replace('/', '_')}.pdf",
        "size": 0,
        "page": f"https://arxiv.org/abs/{aid}",
    }


def resolve_github(rest):
    repo, _, asset = rest.partition("|")
    repo, asset = repo.strip(), asset.strip()
    rel = get_json(f"https://api.github.com/repos/{repo}/releases/latest", headers=gh_headers())
    assets = rel.get("assets", [])
    if not asset:
        raise ValueError("Specify the asset: github:owner/repo|file name. Available: "
                         + ", ".join(a["name"] for a in assets))
    for a in assets:
        if a["name"] == asset:
            return {
                "url": a["browser_download_url"],
                "filename": a["name"],
                "size": int(a.get("size") or 0),
                "page": f"https://github.com/{repo}/releases/latest",
            }
    raise ValueError(f"Asset not found: {asset}")


RESOLVERS = {
    "ia": resolve_ia,
    "commons": resolve_commons,
    "gutenberg": resolve_gutenberg,
    "openverse": resolve_openverse,
    "arxiv": resolve_arxiv,
    "github": resolve_github,
}


def resolve(text):
    src, sep, rest = text.partition(":")
    if not sep or src not in RESOLVERS:
        src, rest = "ia", text          # plain Internet Archive identifier
    return RESOLVERS[src](rest.strip())


def upload(text):
    info = resolve(text)
    limit = MAX_GB * 1024**3
    if info["size"] > limit:
        send_mail(
            f"[File Finder] Too big: {info['filename']}",
            f"The file is {human(info['size'])}, above the {MAX_GB} GB limit.\n{info['page']}",
        )
        return

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "download.bin")
        written = 0
        with requests.get(info["url"], headers=UA, stream=True, timeout=(60, 600)) as r:
            r.raise_for_status()
            with open(path, "wb") as out:
                for chunk in r.iter_content(chunk_size=1024 * 1024):
                    written += len(chunk)
                    if written > limit:
                        raise ValueError(f"File is bigger than the {MAX_GB} GB limit")
                    out.write(chunk)
        link = upload_to_drive(path, info["filename"])

    send_mail(
        f"[File Finder] Uploaded: {info['filename']}",
        f"Saved to your Google Drive (folder: {DRIVE_FOLDER_NAME}).\n\n{link}\n\n"
        f"Source: {info['page']}",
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
