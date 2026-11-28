"""השוואת מודלים של Gemini על משימות הסוכן בעברית.

מריצים אותה את בטרמינל של עצמך (לא אני), כי היא קוראת את המפתח מ-agent/.env.
היא שולחת למודלים רק משפטי בדיקה שהמצאתי (בלי מידע אמיתי), ומדפיסה תוצאות וזמנים.
לא מדפיסה את המפתח.

שימוש:
  .\\.venv\\Scripts\\python.exe compare_models.py
  .\\.venv\\Scripts\\python.exe compare_models.py gemini-2.5-flash gemini-2.5-flash-lite
"""
import calendar
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# ה-tracing של LangSmith כבוי בבדיקה הזאת (עוד לא הגדרנו מפתח).
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

# ברירת מחדל: מודל אחד. מריצים עם שמות שעברו את probe_models.py, למשל: compare_models.py gemini-3.5-flash
DEFAULT_MODELS = ["gemini-3.5-flash"]
PAUSE_SECONDS = 3  # הפסקה בין קריאות, כדי לא לחרוג ממגבלת הקצב של התוכנית החינמית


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


# סוף החודש הנוכחי בפורמט YYYY-MM-DD (התאריך שמצפים לו בבדיקת "עד סוף החודש").
def end_of_month() -> str:
    now = datetime.now(timezone.utc)
    return f"{now.year}-{now.month:02d}-{calendar.monthrange(now.year, now.month)[1]:02d}"


# מחזירה את כל הספרות שמופיעות בטקסט (לבדיקה שהמודל לא המציא מספרים).
def digits_in(text: str) -> set[str]:
    return set(re.findall(r"\d+", text or ""))


# מריצה את כל בדיקות המודל ומחזירה (רשימת תוצאות, מספר קריאות, סך זמן).
def run_model(model: str):
    from app.gemini_llm import GeminiLLM, LlmUnavailable

    llm = GeminiLLM(model, max_retries=1)
    results: list[tuple[str, bool, str]] = []
    timings: list[float] = []

    # מריצה קריאה אחת, מודדת זמן, מתעדת שגיאה, ומחכה בין קריאות.
    def attempt(name: str, call, check):
        print(f"  ... {name}", flush=True)  # מראה התקדמות חיה, כדי לראות איפה זה נתקע
        start = time.time()
        try:
            output = call()
            ok, detail = check(output)
        except LlmUnavailable as error:
            cause = str(error.__cause__ or error)[:160].replace("\n", " ")
            ok, detail = False, f"שגיאת מודל: {cause}"
        except Exception as error:
            ok, detail = False, f"שגיאה: {type(error).__name__}: {str(error)[:160]}"
        timings.append(time.time() - start)
        results.append((name, ok, detail))
        time.sleep(PAUSE_SECONDS)

    # --- סיווג כוונה ---
    intent_cases = [
        ('אני צריכה לוגו לחנות פרחים עד 800 ש"ח', {"post_job"}),
        ("רוצה לפרסם מודעה לפלייר לפתיחת מסעדה", {"post_job"}),
        ("יש לי כמה הצעות, תעזרי לי לבחור גרפיקאית", {"choose_designer"}),
        ("מה מזג האוויר מחר בתל אביב?", {"off_topic"}),
        ("ספרי לי בדיחה", {"off_topic"}),
        ("בא לי משהו עם צבעים חמים לעסק שלי", {"post_job", "unclear"}),
        ("שירות גרפי לחתונה", {"post_job"}),
    ]
    for text, expected in intent_cases:
        attempt(
            f"סיווג: {text[:30]}",
            lambda t=text: llm.classify_intent(t),
            lambda out, e=expected: (out in e, f"קיבלתי {out}, מצופה {sorted(e)}"),
        )

    # --- חילוץ שדות ---
    def check_extract_full(out):
        ok = (
            out.get("category") == "logo"
            and out.get("budget") == 800
            and str(out.get("deadline", "")).startswith(end_of_month())
        )
        return ok, f"{ {k: out.get(k) for k in ('category', 'budget', 'deadline')} }, מצופה logo/800/{end_of_month()}"

    attempt(
        "חילוץ: לוגו, תקציב, סוף החודש",
        lambda: llm.extract_fields('לוגו לחנות פרחים, עד 800 ש"ח, עד סוף החודש', {}, []),
        check_extract_full,
    )
    attempt(
        "חילוץ: בלי תקציב ובלי מועד (לא להמציא)",
        lambda: llm.extract_fields("אני צריכה פלייר לפתיחת מסעדה חדשה", {}, []),
        lambda out: (
            out.get("category") == "flyer" and "budget" not in out and "deadline" not in out,
            f"{ {k: out.get(k) for k in ('category', 'budget', 'deadline')} }",
        ),
    )
    attempt(
        "חילוץ: מענה על קטגוריה חסרה",
        lambda: llm.extract_fields("לוגו", {"title": "עיצוב לחנות פרחים", "description": "עיצוב לחנות פרחים"}, ["category"]),
        lambda out: (out.get("category") == "logo", f"קטגוריה: {out.get('category')}"),
    )
    attempt(
        "חילוץ: התעלמות מפרטי קשר מוסתרים",
        lambda: llm.extract_fields("באנר לאתר, תתקשרי אליי [טלפון] או ל [מייל]", {}, []),
        lambda out: (
            "[טלפון]" not in str(out.get("title", "")) and out.get("category") == "banner",
            f"כותרת: {out.get('title')}",
        ),
    )

    # --- ניסוח מודעה ---
    base = {
        "title": "לוגו לחנות פרחים",
        "description": 'לוגו לחנות פרחים, עד 800 ש"ח, עד סוף החודש',
        "category": "logo",
        "budget": 800,
        "deadline": f"{end_of_month()}T12:00:00+00:00",
    }

    # בודקת שהניסוח לא הוסיף מספרים שלא היו בקלט, ושהקטגוריה והתקציב נשמרו. מדפיסה את הטקסט לקריאה.
    def check_draft(out):
        allowed = digits_in(base["title"] + base["description"]) | {"800"}
        invented = digits_in(out["title"] + out["description"]) - allowed
        ok = not invented and out["budget"] == 800 and out["category"] == "logo"
        return ok, f"מספרים שהומצאו: {sorted(invented) or 'אין'} | כותרת: {out['title']} | תיאור: {out['description'][:140]}"

    attempt("ניסוח ראשון", lambda: llm.draft_ad(base, None), check_draft)
    attempt("ניסוח מחדש: יותר חם", lambda: llm.draft_ad(base, "יותר חם וידידותי"), check_draft)

    # --- פירוש תשובה חופשית ---
    interpret_cases = [
        ("approve_ad", "תעשי את זה יותר חם ומקצועי", "rewrite"),
        ("approve_ad", "תבטלי הכל", "cancel"),
        ("approve_ad", "מה מזג האוויר?", "off_topic"),
        ("approve_ad", "פרסמי", "unclear"),  # אישור בטקסט חופשי מושבת בכוונה
        ("ask_missing", "לוגו", "answer"),
    ]
    for kind, text, expected in interpret_cases:
        attempt(
            f"פירוש ({kind}): {text}",
            lambda k=kind, t=text: llm.interpret_response(k, t, {}),
            lambda out, e=expected: (out["action"] == e, f"קיבלתי {out['action']}, מצופה {e}"),
        )

    return results, timings, llm


# מריצה את ההשוואה על כל המודלים ומדפיסה סיכום לכל אחד.
def main() -> None:
    load_env_file()
    if not os.environ.get("GOOGLE_API_KEY"):
        print("GOOGLE_API_KEY לא נמצא. בדקי שהקובץ agent\\.env קיים ושיש בו שורה GOOGLE_API_KEY=...")
        return
    sys.path.insert(0, str(Path(__file__).parent))

    models = sys.argv[1:] or DEFAULT_MODELS
    summary = []
    for model in models:
        print(f"\n===== {model} =====")
        results, timings, llm = run_model(model)
        for name, ok, detail in results:
            print(f"[{'עבר' if ok else 'נכשל'}] {name}\n        {detail}")
        passed = sum(1 for _, ok, _ in results if ok)
        average = sum(timings) / len(timings) if timings else 0
        summary.append((model, passed, len(results), average, llm.failures))

    print("\n===== סיכום =====")
    for model, passed, total, average, failures in summary:
        print(f"{model}: עברו {passed}/{total} | זמן ממוצע לקריאה {average:.1f} שניות | ניסיונות שנכשלו {failures}")


if __name__ == "__main__":
    main()
