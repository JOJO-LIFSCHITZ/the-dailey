import os
import sys
import requests
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from difflib import SequenceMatcher

def similar(a, b):
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()

def send_email(subject, html_body):
    sender_email = os.environ.get("GMAIL_USER")
    sender_password = os.environ.get("GMAIL_APP_PASSWORD")
    recipient_email = os.environ.get("TO_EMAIL")

    if not sender_email or not sender_password or not recipient_email:
        print("שגיאה: חסרים משתני סביבה לשליחת מייל.")
        return

    try:
        msg = MIMEMultipart('alternative')
        msg['From'] = sender_email
        msg['To'] = recipient_email
        msg['Subject'] = subject
        
        msg.attach(MIMEText(html_body, 'html', 'utf-8'))
        
        server = smtplib.SMTP('smtp.gmail.com', 587)
        server.starttls()
        server.login(sender_email, sender_password)
        server.sendmail(sender_email, recipient_email, msg.as_string())
        server.quit()
        print("המייל המעוצב עם כפתור ה-GitHub נשלח בהצלחה!")
    except Exception as e:
        print(f"שגיאה בשליחת המייל: {e}")

def search_podcast_by_name(podcast_name):
    print(f"מחפש פודקאסט בצורה חכמה עבור: '{podcast_name}'...")
    
    url = f"https://itunes.apple.com/search?term={requests.utils.quote(podcast_name)}&media=podcast&entity=podcast&limit=10"
    headers = {"User-Agent": "Mozilla/5.0"}

    try:
        response = requests.get(url, headers=headers, timeout=15)
        response.raise_for_status()
        data = response.json()
    except Exception as e:
        print(f"שגיאה בחיפוש: {e}")
        return []

    results = []
    seen_urls = set()
    
    for item in data.get("results", []):
        name = item.get("collectionName")
        feed_url = item.get("feedUrl")
        artist = item.get("artistName", "")
        
        if feed_url and feed_url not in seen_urls:
            seen_urls.add(feed_url)
            score = similar(podcast_name, name)
            results.append({
                "title": name,
                "artist": artist,
                "rss": feed_url,
                "score": score
            })

    results = sorted(results, key=lambda x: x['score'], reverse=True)
    return results[:5]

if __name__ == "__main__":
    query = os.environ.get("PODCAST_NAME")
    if query:
        feeds = search_podcast_by_name(query)
        if feeds:
            html_body = f"""
            <div dir="rtl" style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
                <h2 style="color: #2c3e50;">תוצאות חיפוש חכם לפודקאסט: "{query}"</h2>
                <p>הנה התוצאות המתאימות ביותר שנמצאו עבורך:</p>
                <hr style="border: 0; border-top: 1px solid #eee;">
            """
            
            for f in feeds:
                print(f"מצאתי: {f['title']} ({f['artist']}) - ציון רלוונטיות: {f['score']:.2f}")
                
                # קישור לכפתור שמוביל ישירות לעמוד ה-Actions ב-GitHub
                github_actions_link = "https://github.com/JOJO-LIFSCHITZ/the-dailey/actions"
                
                html_body += f"""
                <div style="margin-bottom: 20px; padding: 15px; background: #f9f9f9; border-radius: 8px; border: 1px solid #ddd;">
                    <h3 style="margin: 0 0 10px 0; color: #e67e22;">{f['title']}</h3>
                    <p style="margin: 5px 0;"><strong>יוצר:</strong> {f['artist']}</p>
                    <p style="margin: 5px 0;"><strong>כתובת RSS:</strong> <a href="{f['rss']}" target="_blank" style="color: #2980b9; word-break: break-all;">{f['rss']}</a></p>
                    <div style="margin-top: 12px;">
                        <a href="{github_actions_link}" target="_blank" style="background-color: #24292e; color: white; padding: 8px 15px; text-decoration: none; border-radius: 4px; font-weight: bold; display: inline-block;">🐙 פתח ב-GitHub Actions</a>
                    </div>
                </div>
                """
            
            html_body += "</div>"
            
            send_email(f"תוצאות חיפוש RSS עבור: {query}", html_body)
        else:
            print("לא נמצאו תוצאות מתאימות.")
