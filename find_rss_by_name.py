import os
import sys
import requests
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

def send_email(subject, body):
    sender_email = os.environ.get("GMAIL_USER")
    sender_password = os.environ.get("GMAIL_APP_PASSWORD")
    recipient_email = os.environ.get("TO_EMAIL")

    if not sender_email or not sender_password or not recipient_email:
        print("שגיאה: חסרים משתני סביבה לשליחת מייל.")
        return

    try:
        msg = MIMEMultipart()
        msg['From'] = sender_email
        msg['To'] = recipient_email
        msg['Subject'] = subject
        
        msg.attach(MIMEText(body, 'plain', 'utf-8'))
        
        server = smtplib.SMTP('smtp.gmail.com', 587)
        server.starttls()
        server.login(sender_email, sender_password)
        server.sendmail(sender_email, recipient_email, msg.as_string())
        server.quit()
        print("המייל נשלח בהצלחה לתיבת הדואר שלך!")
    except Exception as e:
        print(f"שגיאה בשליחת המייל: {e}")

def search_podcast_by_name(podcast_name):
    print(f"מחפש פודקאסט בשם: '{podcast_name}'...")
    
    url = f"https://itunes.apple.com/search?term={requests.utils.quote(podcast_name)}&media=podcast&entity=podcast"
    headers = {"User-Agent": "Mozilla/5.0"}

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
    if query:
        feeds = search_podcast_by_name(query)
        if feeds:
            email_body = f"תוצאות חיפוש עבור הפודקאסט: {query}\n\n"
            for f in feeds:
                line = f"שם: {f['title']}\nיוצר: {f['artist']}\nRSS: {f['rss']}\n" + "-"*30 + "\n"
                print(line)
                email_body += line
            
            send_email(f"Podcast RSS: {query}", email_body)
        else:
            print("לא נמצאו תוצאות.")
