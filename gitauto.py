import json
import os
import feedparser
import requests

FEEDS = [
    "https://feeds.simplecast.com/54nAGcIl",

]

STATE_FILE = "seen.json"
DOWNLOAD_DIR = "podcasts"
TEST_SEND = os.environ.get("TEST_SEND") == "true"


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def download_podcast(url, filename):
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    path = os.path.join(DOWNLOAD_DIR, filename)
    headers = {"User-Agent": "Mozilla/5.0"}
    with requests.get(url, headers=headers, stream=True, timeout=180) as r:
        r.raise_for_status()
        with open(path, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 256):
                f.write(chunk)
    return path


def process_entry(feed_title, entry):
    title = entry.get("title", "New episode")
    enclosures = entry.get("enclosures", [])
    if not enclosures:
        print(f"No audio file found for: {title}")
        return

    full_name = f"{feed_title} - {title}"
    # החלפת הסוגריים המרובעים בגרשיים בתווים המותרים בשם הקובץ
    safe = "".join(c for c in full_name[:100] if c.isalnum() or c in " -_.,()'") or "episode"
    filename = f"{safe}.mp3"
    
    print(f"Downloading: {filename}")
    try:
        download_podcast(enclosures[0]["href"], filename)
    except Exception as e:
        print(f"Failed to download {filename}: {e}")


def main():
    state = load_state()
    for feed_url in FEEDS:
        if not feed_url.strip():
            continue

        parsed = feedparser.parse(feed_url)
        if not parsed.entries:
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
