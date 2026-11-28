"""כללי התקינות של שדות המודעה.

הכללים משקפים את הכללים של ה-API של האתר (POST /api/jobs, לפי docs/api.md),
כדי שנגלה בעיות לפני שליחה, ונוכל להסביר למשתמשת מה לתקן.
"""
from datetime import datetime, timezone

CATEGORIES = ("logo", "flyer", "banner", "social", "video", "ad", "other")
REQUIRED_FIELDS = ("title", "description", "category")


# מחזירה את שמות שדות החובה שעדיין חסרים (כותרת, תיאור, קטגוריה).
def missing_fields(fields: dict) -> list[str]:
    return [name for name in REQUIRED_FIELDS if not fields.get(name)]


# ממירה טקסט תאריך (ISO) לאובייקט זמן. אם אין אזור זמן, מניחה UTC. אם לא תקין, מחזירה None.
def parse_deadline(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


# בודקת שדות מודעה לפי כללי האתר. מחזירה רשימת שגיאות בעברית (ריקה = תקין).
def validate_ad(fields: dict, now: datetime) -> list[str]:
    errors: list[str] = []

    title = fields.get("title") or ""
    if not 3 <= len(title) <= 150:
        errors.append("הכותרת צריכה להיות באורך 3 עד 150 תווים")

    if not (fields.get("description") or "").strip():
        errors.append("חסר תיאור")

    if fields.get("category") not in CATEGORIES:
        errors.append("כדאי לבחור קטגוריה מהרשימה")

    budget = fields.get("budget")
    if budget is not None:
        try:
            if float(budget) < 0:
                errors.append("התקציב צריך להיות מספר חיובי")
        except (TypeError, ValueError):
            errors.append("התקציב צריך להיות מספר")

    deadline = fields.get("deadline")
    if deadline is not None:
        parsed = parse_deadline(deadline)
        if parsed is None:
            errors.append("כדאי לוודא שהמועד הוא תאריך תקין")
        elif parsed <= now:
            errors.append("המועד צריך להיות בעתיד")

    return errors
