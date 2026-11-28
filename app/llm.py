"""שכבת המודל: ממשק אחד, כך שאפשר להחליף מודל במקום אחד בלבד.

כאן מוגדר מה הסוכן יכול לבקש מהמודל (סיווג כוונה, חילוץ שדות, ניסוח מודעה, פירוש תשובה).
FakeLLM הוא מודל מזויף שפועל לפי כללים קבועים ותמיד נותן אותה תשובה.
הוא קיים כדי לבדוק את הקוד שלנו (ענפים, לולאות, interrupts), ולא כדי לבדוק
את האיכות של מודל אמיתי או של פרומפטים.
"""
import calendar
import re
from datetime import datetime, timezone
from typing import Callable, Protocol


# הממשק שכל מודל (אמיתי או מזויף) חייב לממש.
class LLM(Protocol):
    # מסווגת הודעה לאחת הכוונות: post_job, choose_designer, off_topic או unclear.
    def classify_intent(self, text: str) -> str:
        ...

    # מחלצת מהטקסט את שדות המודעה שנמצאו בו (רק את אלה שנמצאו).
    def extract_fields(self, text: str, current: dict, missing: list[str]) -> dict:
        ...

    # מנסחת את המודעה. אם יש הערה (note), זו בקשה לניסוח מחדש.
    def draft_ad(self, base: dict, note: str | None) -> dict:
        ...

    # מפרשת טקסט חופשי כתשובה לשאלה ממתינה, ומחזירה {"action": ..., "payload": {...}}.
    def interpret_response(self, kind: str, text: str, context: dict) -> dict:
        ...

    # משווה הצעות לדרישות המודעה. מחזירה:
    # {"best_id", "best_reason", "best_cons", "ranking": [{"id", "reason"}]} (ranking = שאר ההצעות, מהטובה לפחות).
    def compare_proposals(self, job: dict, proposals: list[dict]) -> dict:
        ...


# מילות מפתח שמזהות קטגוריה (ל-FakeLLM בלבד).
CATEGORY_KEYWORDS = {
    "logo": ("לוגו",),
    "flyer": ("פלייר", "עלון"),
    "banner": ("באנר",),
    "social": ("רשתות", "פוסט", "אינסטגרם", "פייסבוק"),
    "video": ("סרטון", "וידאו", "אנימציה"),
    "ad": ("פרסומת", "קמפיין"),
}
_BUDGET_RE = re.compile(r'(\d[\d,]*(?:\.\d+)?)\s*(?:ש["״]ח|שח|₪|שקל)')
_ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_POST_HINTS = ("מודעה", "לוגו", "פלייר", "באנר", "עיצוב", "גרפיקה", "סרטון",
               "פרסומת", "רשתות", "קמפיין", "צריכה", "צריך")
_CHOOSE_HINTS = ("הצעות", "גרפיקאית", "לבחור")
_OFF_TOPIC_RE = re.compile(r"מזג האוויר|\bבדיחה\b|\bשיר\b|weather|joke")
_CANCEL_WORDS = ("בטל", "ביטול")
_APPROVE_WORDS = ("מאשרת", "מאשר", "אשרי", "פרסמי", "מעולה", "אישור")
_REWRITE_WORDS = ("שני", "תעשי", "נסחי", "ניסוח", "יותר", "פחות")
_YES_WORDS = ("כן", "נסי")


# מחזירה את הזמן הנוכחי ב-UTC (ברירת המחדל של השעון של FakeLLM).
def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# מודל מזויף לבדיקות: פועל לפי כללים קבועים, ולכן התוצאות צפויות ובלי רשת ובלי עלות.
class FakeLLM:
    # יוצרת מודל מזויף. "now" הוא השעון (בבדיקות מחליפים בשעון קבוע). calls שומר אילו פעולות נקראו.
    def __init__(self, now: Callable[[], datetime] = _utcnow):
        self.now = now
        self.calls: list[str] = []

    # מסווגת כוונה לפי מילות מפתח: בחירת גרפיקאית, פרסום מודעה, נושא זר, או לא ברור.
    def classify_intent(self, text: str) -> str:
        self.calls.append("classify_intent")
        if any(hint in text for hint in _CHOOSE_HINTS):
            return "choose_designer"
        if any(hint in text for hint in _POST_HINTS):
            return "post_job"
        if _OFF_TOPIC_RE.search(text):
            return "off_topic"
        return "unclear"

    # מחלצת קטגוריה, תקציב, מועד, כותרת ותיאור מהטקסט (רק מה שנמצא ועוד לא הוגדר).
    def extract_fields(self, text: str, current: dict, missing: list[str]) -> dict:
        self.calls.append("extract_fields")
        found: dict = {}

        for category, words in CATEGORY_KEYWORDS.items():
            if any(word in text for word in words):
                found["category"] = category
                break

        budget_match = _BUDGET_RE.search(text)
        if budget_match:
            value = float(budget_match.group(1).replace(",", ""))
            found["budget"] = int(value) if value == int(value) else value

        now = self.now()
        if "סוף החודש" in text:
            last_day = calendar.monthrange(now.year, now.month)[1]
            found["deadline"] = datetime(now.year, now.month, last_day, 12, tzinfo=timezone.utc).isoformat()
        else:
            date_match = _ISO_DATE_RE.search(text)
            if date_match:
                found["deadline"] = f"{date_match.group(0)}T12:00:00+00:00"

        if "title" not in current:
            head = re.split(r",| עד ", text)[0].strip()
            if len(head) >= 3:
                found["title"] = head[:150]
        if "description" not in current and text.strip():
            found["description"] = text.strip()
        return found

    # מנסחת מודעה: מעתיקה את הבסיס, ואם יש הערה, מוסיפה אותה לתיאור (כדי שיהיה אפשר לבדוק).
    def draft_ad(self, base: dict, note: str | None) -> dict:
        self.calls.append("draft_ad")
        result = dict(base)
        if note:
            result["description"] = f"{base.get('description', '')}\n(עודכן לפי ההערה: {note})"
            budget_change = re.search(r"תקציב\D{0,10}(\d+)", note)
            if budget_change:
                result["budget"] = int(budget_change.group(1))
            date_change = _ISO_DATE_RE.search(note)
            if date_change:
                result["deadline"] = f"{date_change.group(0)}T12:00:00+00:00"
        return result

    # משווה הצעות לפי כללים פשוטים: התאמת קטגוריה, מחיר בתוך התקציב, ומחיר נמוך יותר. תוצאה צפויה לבדיקות.
    def compare_proposals(self, job: dict, proposals: list[dict]) -> dict:
        self.calls.append("compare_proposals")
        budget = job.get("budget")

        def score(p: dict):
            category_match = job.get("category") in (p.get("categories") or [])
            within = budget is None or (p.get("price") is not None and p["price"] <= budget)
            price = p["price"] if p.get("price") is not None else float("inf")
            return (-int(category_match), -int(within), price)

        def reason(p: dict) -> str:
            parts = []
            if job.get("category") in (p.get("categories") or []):
                parts.append("מתמחה בקטגוריה")
            if p.get("price") is None:
                parts.append("מחיר: לא צוין")
            elif budget is not None:
                parts.append("מחיר בתוך התקציב" if p["price"] <= budget else "מחיר מעל התקציב")
            return ", ".join(parts) or "לא צוין"

        ordered = sorted(proposals, key=score)
        best, rest = ordered[0], ordered[1:]
        cons = "מחיר מעל התקציב" if best.get("price") is not None and budget is not None and best["price"] > budget else "לא צוין"
        return {
            "best_id": best["id"],
            "best_reason": reason(best),
            "best_cons": cons,
            "ranking": [{"id": p["id"], "reason": reason(p)} for p in rest],
        }

    # מפרשת טקסט חופשי כתשובה לשאלה ממתינה (אישור, ביטול, ניסוח מחדש, מענה, נושא זר, או לא ברור).
    def interpret_response(self, kind: str, text: str, context: dict) -> dict:
        self.calls.append("interpret_response")
        if _OFF_TOPIC_RE.search(text):
            return {"action": "off_topic", "payload": {}}
        if any(word in text for word in _CANCEL_WORDS):
            return {"action": "cancel", "payload": {}}
        if kind == "ask_missing":
            return {"action": "answer", "payload": {"text": text}}
        if kind == "retry_publish":
            if any(word in text for word in _YES_WORDS):
                return {"action": "retry", "payload": {}}
            return {"action": "unclear", "payload": {}}
        if kind == "approve_ad":
            if any(word in text for word in _APPROVE_WORDS):
                return {"action": "approve", "payload": {}}
            if any(word in text for word in _REWRITE_WORDS):
                return {"action": "rewrite", "payload": {"note": text}}
        return {"action": "unclear", "payload": {}}
