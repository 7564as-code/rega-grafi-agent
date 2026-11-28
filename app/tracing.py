"""הפעלת ה-tracing של LangSmith (תיעוד כל ריצה של הסוכן).

קוראים לפונקציה כאן אחרי טעינת משתני הסביבה. ה-tracing פעיל כברירת מחדל כשיש מפתח LangSmith.
אפשר לכבות אותו במפורש עם LANGSMITH_TRACING=false.

מה נשלח ל-LangSmith: ה-state של הגרף והקריאות למודל. הטקסט כבר עבר הסתרת טלפון ומייל לפני
שנכנס לגרף, והקוקי של המשתמשת לא נמצא ב-state או ב-config (הוא עובר ב-ContextVar).
"""
import os

DEFAULT_PROJECT = "rega-grafi-agent"


# מגדירה את ה-tracing לפי משתני הסביבה, ומחזירה האם הוא פעיל. בלי מפתח הוא כבוי.
def configure_tracing() -> bool:
    has_key = bool(os.environ.get("LANGSMITH_API_KEY", "").strip())
    switched_off = os.environ.get("LANGSMITH_TRACING", "").strip().lower() in ("false", "0", "no", "off")
    enabled = has_key and not switched_off
    os.environ["LANGSMITH_TRACING"] = "true" if enabled else "false"
    if enabled and not os.environ.get("LANGSMITH_PROJECT", "").strip():
        os.environ["LANGSMITH_PROJECT"] = DEFAULT_PROJECT
    return enabled
