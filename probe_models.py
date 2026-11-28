"""בדיקה מהירה: אילו מודלים של Gemini באמת עובדים עם המפתח שלך (קריאה אחת קטנה לכל מודל).

רשימת המודלים של Google מציגה גם מודלים שאי אפשר להשתמש בהם (404), ולכן בודקים בפועל.
כל קריאה היא סיווג כוונה של משפט אחד, כך שנבדק גם פלט מובנה.
מריצים אותה את בטרמינל של עצמך (לא אני). לא מדפיסה את המפתח.

שימוש:
  .\\.venv\\Scripts\\python.exe probe_models.py
  .\\.venv\\Scripts\\python.exe probe_models.py gemini-3.5-flash gemini-3.6-flash
"""
import os
import sys
import time
from pathlib import Path

# ה-tracing של LangSmith כבוי בבדיקה הזאת.
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

DEFAULT_MODELS = [
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.7-flash",
    "gemini-3.8-flash",
    "gemini-3.1-flash-lite",
    "gemini-flash-latest",
    "gemini-flash-lite-latest",
]
PAUSE_SECONDS = 3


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


# בודקת מודל אחד: קריאה אחת, בלי ניסיונות חוזרים, ומדפיסה תוצאה, זמן, ושגיאה קצרה אם יש.
def probe(model: str) -> None:
    from app.gemini_llm import GeminiLLM, LlmUnavailable

    llm = GeminiLLM(model, max_retries=0)
    start = time.time()
    try:
        intent = llm.classify_intent("אני צריכה לוגו לחנות פרחים")
        print(f"[עובד] {model}: סיווג={intent}, זמן {time.time() - start:.1f} שניות", flush=True)
    except LlmUnavailable as error:
        cause = str(error.__cause__ or error).replace("\n", " ")[:200]
        print(f"[נכשל] {model} ({time.time() - start:.1f} שניות): {cause}", flush=True)
    except Exception as error:
        print(f"[שגיאה] {model}: {type(error).__name__}: {str(error)[:200]}", flush=True)


# מריצה את הבדיקה על כל המודלים, עם הפסקה קצרה ביניהם.
def main() -> None:
    load_env_file()
    if not os.environ.get("GOOGLE_API_KEY"):
        print("GOOGLE_API_KEY לא נמצא. בדקי שהקובץ agent\\.env קיים ושיש בו שורה GOOGLE_API_KEY=...")
        return
    sys.path.insert(0, str(Path(__file__).parent))
    for model in sys.argv[1:] or DEFAULT_MODELS:
        probe(model)
        time.sleep(PAUSE_SECONDS)


if __name__ == "__main__":
    main()
