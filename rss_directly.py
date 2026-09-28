import os
import sys
import feedparser
import requests
from pathlib import Path

def download_latest_episodes(rss_url, download_dir="downloads", max_episodes=3):
    print(בודק את ה-RSS: {rss_url}...)
    
    # יצירת תיקיית הורדות אם אינה קיימת
    Path(download_dir).mkdir(parents=True, exist_ok=True)
    
    # קריאת ה-RSS באמצעות feedparser
    feed = feedparser.parse(rss_url)
    
    if not feed.entries:
        print("שגיאה: לא נמצאו פרקים בפיד ה-RSS הזה.")
        return
    
    print( נמצאו {len(feed.entries)} פרקים. מוריד את {max_episodes} האחרונים...)
    
    count = 0
    for entry in feed.entries:
        if count >= max_episodes:
            break
            
        # חיפוש קישור להורדת קובץ האודיו (mp3)
        audio_url = None
        for link in entry.get('links', []):
            if 'audio' in link.get('type', '') or link.get('href', '').endswith('.mp3'):
                audio_url = link.get('href')
                break
                
        # גיבוי: אם לא נמצא ב-links, נחפש ב-enclosures
        if not audio_url and hasattr(entry, 'enclosures'):
            for enc in entry.enclosures:
                if 'audio' in enc.get('type', ''):
                    audio_url = enc.get('href')
                    break
                    
        if not audio_url:
            # ניסיון אחרון למצוא קישור שמסתיים ב-.mp3
            if hasattr(entry, 'link') and entry.link.endswith('.mp3'):
                audio_url = entry.link

        if audio_url:
            # ניקוי שם הקובץ מתווים אסורים במערכת הקבצים
            safe_title = "".join([c if c.isalnum() or c in (' ', '-', '_') else '_' for c in entry.title])
            file_path = os.path.join(download_dir, f"{safe_title}.mp3")
            
            if os.path.exists(file_path):
                print(f"הקובץ כבר קיים: {safe_title}")
                count += 1
                continue
                
            print(f"מוריד: {entry.title}...")
            try:
                headers = {"User-Agent": "Mozilla/5.0"}
                response = requests.get(audio_url, headers=headers, stream=True, timeout=30)
                response.raise_for_status()
                
                with open(file_path, 'wb') as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)
                print(ف"הורדה הושלמה: {file_path}")
                count += 1
            except Exception as e:
                print(f"שגיאה בהורדת הקובץ {entry.title}: {e}")
        else:
            print(f"לא נמצא קישור אודיו תקין עבור הפרק: {entry.title}")

if __name__ == "__main__":
    # מקבל את כתובת ה-RSS ממשתנה הסביבה או מהקלט
    rss_input = os.environ.get("RSS_URL")
    
    if rss_input:
        download_latest_episodes(rss_input)
    else:
        print("לא סופקה כתובת RSS להורדה.")
