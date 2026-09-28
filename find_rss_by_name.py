import os
import sys
import requests
import hashlib
import time

def search_podcast_by_name(podcast_name):
    printמחפש פודקאסט בשם: '{podcast_name}'...")
    
    # שימוש ב-Podcast Index API החינמי
    # הערה: אם תרצה, אפשר לרשום מפתחות API אמיתיים, אבל לצורך הדגמה נשתמש בחיפוש פתוח או ב-iTunes Search API החינמי שהוא נוח מאוד לשמות
    
    url = f"https://itunes.apple.com/search?term={requests.utils.quote(podcast_name)}&media=podcast&entity=podcast"
    
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
    }

    try:
        response = requests.get(url, headers=headers, timeout=15)
        response.raise_for_status()
        data = response.json()
    except Exception as e:
        print(f"שגיאה בחיפוש: {e}")
        return []

    results = []
    for item in data.get("results", []):
        name = item.get("collectionName")
        feed_url = item.get("feedUrl")
        artist = item.get("artistName", "")
        if feed_url:
            results.append({
                "title": name,
                "artist": artist,
                "rss": feed_url
            })

    return results

if __name__ == "__main__":
    query = os.environ.get("PODCAST_NAME")
    if not query:
        query = input("הכנס את שם הפודקאסט: ").strip()
    
    if query:
        feeds = search_podcast_by_name(query)
        if feeds:
            print(f"\nמצאו {len(feeds)} תוצאות:\n" + "="*50)
            for f in feeds:
                print(f"שם: {f['title']}")
                print(f"יוצר: {f['artist']}")
                print(f"RSS: {f['rss']}")
                print("-" * 50)
        else:
            print("\nלא נמצאו תוצאות עבור שם זה.")
