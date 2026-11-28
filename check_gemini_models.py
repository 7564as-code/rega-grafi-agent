"""בדיקה חד-פעמית: אילו מודלים של Gemini זמינים עם המפתח שלך.

מריצים אותה את בטרמינל של עצמך (לא אני), כי היא קוראת את המפתח מ-agent/.env.
היא מדפיסה רק שמות מודלים. היא לא מדפיסה את המפתח.
משתמשת רק בספריית Python הרגילה (בלי חבילות נוספות).
"""
import json
import os
import urllib.error
import urllib.request
from pathlib import Path


# קוראת את agent/.env (שורות מהצורה NAME=value) לתוך משתני הסביבה של התהליך הזה בלבד.
def load_env_file() -> None:
    path = Path(__file__).parent / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        os.environ.setdefault(name.strip(), value.strip().strip('"').strip("'"))


# פונה ל-API של Google, ומדפיסה את המודלים שתומכים ביצירת טקסט. המפתח נשלח בכותרת.
def main() -> None:
    load_env_file()
    key = os.environ.get("GOOGLE_API_KEY", "")
    if not key:
        print("GOOGLE_API_KEY לא נמצא. בדקי שהקובץ agent\\.env קיים ושיש בו שורה GOOGLE_API_KEY=...")
        return

    request = urllib.request.Request(
        "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
        headers={"x-goog-api-key": key},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.load(response)
    except urllib.error.HTTPError as error:
        print(f"Google החזיר שגיאה {error.code}. בדרך כלל זה אומר שהמפתח שגוי או לא פעיל.")
        return
    except urllib.error.URLError as error:
        print(f"בעיית רשת: {error.reason}")
        return

    names = sorted(
        model["name"].removeprefix("models/")
        for model in data.get("models", [])
        if "generateContent" in model.get("supportedGenerationMethods", [])
    )
    print(f"המפתח עובד. נמצאו {len(names)} מודלים שתומכים ביצירת טקסט:")
    for name in names:
        print(" -", name)


if __name__ == "__main__":
    main()
