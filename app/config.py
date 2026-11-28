"""קובץ ההגדרות של הסוכן.

הקובץ הזה קורא את כל ההגדרות (מכסות, מגבלות, כתובות) ממשתני סביבה בלבד.
כך אפשר לשנות ערכים בלי לגעת בקוד, ומפתחות סודיים אף פעם לא נכתבים בקוד.
"""
import os
from dataclasses import dataclass


# קוראת משתנה סביבה שהוא מספר שלם. אם הוא ריק או לא קיים, מחזירה את ברירת המחדל.
def _int(name: str, default: int | None) -> int | None:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


# קוראת משתנה סביבה שהוא טקסט. אם הוא ריק או לא קיים, מחזירה את ברירת המחדל.
def _str(name: str, default: str) -> str:
    raw = os.environ.get(name, "").strip()
    return raw or default


# קוראת משתנה סביבה שהוא כן/לא (למשל true, 1, yes). אם חסר, מחזירה את ברירת המחדל.
def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


# מחזיק את כל ההגדרות במקום אחד. ערך None אומר "עוד לא הוגדרה מגבלה".
@dataclass(frozen=True)
class Settings:
    max_new_threads_per_day: int = 5
    max_revisions_per_thread: int = 5
    max_offtopic_streak: int = 3
    thread_ttl_days: int = 7
    llm_max_retries: int = 2
    # עוד לא הוחלט על הערכים האלה: None אומר שאין מגבלה.
    global_daily_llm_calls: int | None = None
    max_message_chars: int | None = None
    max_output_tokens: int | None = None
    run_lock_timeout_seconds: int | None = None
    site_public_url: str = "https://rega-grafi-react-project.vercel.app"
    use_mock_site_api: bool = False
    # המודל שנבחר (עבד בבדיקה, מהיר מספיק). משתנה סביבה LLM_MODEL מאפשר להחליף בלי לגעת בקוד.
    llm_model: str = "gemini-3.5-flash"
    use_fake_llm: bool = False


# בונה אובייקט הגדרות מלא מתוך משתני הסביבה, עם ברירות מחדל לערכים חסרים.
def load_settings() -> Settings:
    d = Settings()
    return Settings(
        max_new_threads_per_day=_int("MAX_NEW_THREADS_PER_DAY", d.max_new_threads_per_day),
        max_revisions_per_thread=_int("MAX_REVISIONS_PER_THREAD", d.max_revisions_per_thread),
        max_offtopic_streak=_int("MAX_OFFTOPIC_STREAK", d.max_offtopic_streak),
        thread_ttl_days=_int("THREAD_TTL_DAYS", d.thread_ttl_days),
        llm_max_retries=_int("LLM_MAX_RETRIES", d.llm_max_retries),
        global_daily_llm_calls=_int("GLOBAL_DAILY_LLM_CALLS", None),
        max_message_chars=_int("MAX_MESSAGE_CHARS", None),
        max_output_tokens=_int("MAX_OUTPUT_TOKENS", None),
        run_lock_timeout_seconds=_int("RUN_LOCK_TIMEOUT_SECONDS", None),
        site_public_url=_str("SITE_PUBLIC_URL", d.site_public_url),
        use_mock_site_api=_bool("USE_MOCK_SITE_API", d.use_mock_site_api),
        llm_model=_str("LLM_MODEL", d.llm_model),
        use_fake_llm=_bool("USE_FAKE_LLM", d.use_fake_llm),
    )
