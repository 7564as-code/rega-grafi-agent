"""החיבור האמיתי ל-Gemini (מממש את אותו ממשק כמו FakeLLM).

כל בקשה למודל מבקשת פלט מובנה (שדות מוגדרים מראש), כדי שלא נצטרך לפענח טקסט חופשי.
עקרונות:
- המודל משכתב רק כותרת ותיאור. שאר השדות (קטגוריה, תקציב, מועד) נשמרים מהקוד,
  כדי שהמודל לא יוכל להמציא נתונים.
- טקסט המשתמשת עטוף בתוחמות ומטופל כנתונים, ולא כהוראות.
- מוני ההצלחות והכשלונות (successes, failures) מיועדים להגבלת העלויות בשכבת ה-API.
- אישור פרסום בטקסט חופשי אינו נתמך כאן בכוונה: אישור מפורש מתבצע בכפתור בלבד.
"""
import json
import re
import time
from datetime import datetime, timezone
from typing import Callable, Literal, Optional

from pydantic import BaseModel

from app import prompts


# מחזירה את הזמן הנוכחי ב-UTC (ברירת המחדל של השעון).
def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# שגיאה שאומרת שהמודל לא זמין (כל הניסיונות נכשלו). שכבת ה-API תמיר אותה ל-503.
class LlmUnavailable(Exception):
    pass


# מבנה התשובה לסיווג כוונה.
class _Intent(BaseModel):
    intent: Literal["post_job", "choose_designer", "off_topic", "unclear"]


# מבנה התשובה לחילוץ שדות. כל שדה אופציונלי: null אומר "לא צוין".
class _Extracted(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    category: Optional[Literal["logo", "flyer", "banner", "social", "video", "ad", "other"]] = None
    budget: Optional[float] = None
    deadline: Optional[str] = None  # YYYY-MM-DD


# מבנה התשובה לניסוח מודעה: כותרת ותיאור, ושינויים בשדות אחרים רק אם הערת התיקון ביקשה אותם במפורש.
class _Draft(BaseModel):
    title: str
    description: str
    new_budget: Optional[float] = None
    new_deadline: Optional[str] = None  # YYYY-MM-DD
    new_category: Optional[Literal["logo", "flyer", "banner", "social", "video", "ad", "other"]] = None
    remove_budget: bool = False
    remove_deadline: bool = False


# פריט בדירוג ההצעות: מזהה הצעה וסיבה קצרה.
class _RankItem(BaseModel):
    id: str
    reason: str


# מבנה התשובה להשוואת הצעות.
class _Compare(BaseModel):
    best_id: str
    best_reason: str
    best_cons: str
    ranking: list[_RankItem]


# מבנה התשובה לפירוש תשובה חופשית של המשתמשת.
class _Response(BaseModel):
    action: Literal["rewrite", "cancel", "answer", "retry", "off_topic", "unclear"]
    note: Optional[str] = None


# אילו פעולות מותר למודל להחזיר לכל סוג שאלה ממתינה (בלי "approve": אישור רק בכפתור).
ALLOWED_ACTIONS = {
    "approve_ad": ("rewrite", "cancel", "off_topic", "unclear"),
    "ask_missing": ("answer", "cancel", "off_topic", "unclear"),
    "retry_publish": ("cancel", "off_topic", "unclear"),  # ניסיון חוזר הוא פעולה חיצונית: בכפתור בלבד
}

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RETRY_WAIT_SECONDS = (2, 6, 12)


# עוטפת טקסט של משתמשת בתוחמות, כדי שהמודל יתייחס אליו כנתונים.
def _wrap(text: str) -> str:
    return f"<user_message>\n{text}\n</user_message>"


# מודל אמיתי (Gemini דרך LangChain). אפשר להזריק chat מזויף לבדיקות.
class GeminiLLM:
    # יוצרת את החיבור. model הוא שם המודל. chat מיועד להזרקת תחליף בבדיקות (אחרת נוצר Gemini אמיתי).
    def __init__(
        self,
        model: str,
        now: Callable[[], datetime] = _utcnow,
        max_retries: int = 2,
        max_output_tokens: int | None = None,
        chat=None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if chat is None:
            from langchain_google_genai import ChatGoogleGenerativeAI

            # max_retries=0: הניסיונות החוזרים מנוהלים אצלנו (כדי לספור אותם ולא לחכות ארוך).
            # timeout: קריאה שנתקעת נכשלת אחרי זמן סביר ולא נשארת תלויה.
            # בלי temperature: המודלים החדשים מתעלמים ממנה ומציגים אזהרה (הדגימה קבועה אצלם).
            options: dict = {"model": model, "max_retries": 0, "timeout": 60}
            if max_output_tokens:
                options["max_output_tokens"] = max_output_tokens
            chat = ChatGoogleGenerativeAI(**options)
        self._chat = chat
        self.model = model
        self.now = now
        self.max_retries = max_retries
        self._sleep = sleep
        self.successes = 0  # קריאות שהצליחו (נספרות במכסת המשתמשת)
        self.failures = 0  # ניסיונות שנכשלו (נספרים רק במפסק הכללי)

    # שולחת בקשה למודל ומחזירה תשובה מובנה. מנסה שוב עד max_retries פעמים; אחרת זורקת LlmUnavailable.
    def _call(self, schema, system: str, user: str):
        structured = self._chat.with_structured_output(schema)
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                result = structured.invoke([("system", system), ("human", user)])
                if result is None:
                    raise ValueError("empty model response")
                self.successes += 1
                return result
            except Exception as error:  # כל כשל (רשת, מכסה, פלט לא תקין) נחשב ניסיון שנכשל
                self.failures += 1
                last_error = error
                if attempt < self.max_retries:
                    # המתנה ארוכה יותר בין ניסיונות (2, 6, 12 שניות): עומס (503) ומגבלת קצב (429) נפתרים בדרך כלל בהמתנה.
                    self._sleep(RETRY_WAIT_SECONDS[min(attempt, len(RETRY_WAIT_SECONDS) - 1)])
        raise LlmUnavailable(f"model call failed after {self.max_retries + 1} attempts") from last_error

    # בקשה כללית למודל עם פלט מובנה (משמשת גם את ה-LLM-as-judge בהערכה). עוברת את אותם ניסיונות חוזרים ומונים.
    def ask(self, schema, system: str, user: str):
        return self._call(schema, system, user)

    # מסווגת כוונה: פרסום מודעה, בחירת גרפיקאית, נושא זר, או לא ברור.
    def classify_intent(self, text: str) -> str:
        return self._call(_Intent, prompts.INTENT, _wrap(text)).intent

    # מחלצת שדות מודעה מהטקסט. לא דורסת כותרת או תיאור שכבר ידועים, וממירה תאריך לפורמט שהאתר מקבל.
    def extract_fields(self, text: str, current: dict, missing: list[str]) -> dict:
        context = (
            f"Today's date: {self.now().date().isoformat()}\n"
            f"Already known fields: {sorted(current.keys())}\n"
            f"Missing fields the user may be answering: {missing}\n"
            f"{_wrap(text)}"
        )
        result = self._call(_Extracted, prompts.EXTRACT, context)

        found: dict = {}
        if result.category:
            found["category"] = result.category
        if result.budget is not None and result.budget >= 0:
            found["budget"] = int(result.budget) if result.budget == int(result.budget) else result.budget
        if result.deadline and _DATE_RE.match(result.deadline):
            found["deadline"] = f"{result.deadline}T12:00:00+00:00"
        if "title" not in current and result.title and len(result.title.strip()) >= 3:
            found["title"] = result.title.strip()[:150]
        if "description" not in current and result.description and result.description.strip():
            found["description"] = result.description.strip()
        return found

    # מנסחת מודעה: המודל משכתב כותרת ותיאור. תקציב, מועד וקטגוריה משתנים רק כשיש הערת תיקון
    # שביקשה זאת במפורש; בלי הערה הם תמיד נשארים כמו שהיו (כדי שלא יומצאו נתונים).
    def draft_ad(self, base: dict, note: str | None) -> dict:
        user = (
            f"Today's date: {self.now().date().isoformat()}\n"
            f"Category: {base.get('category')}\n"
            f"Budget: {base.get('budget')}\n"
            f"Deadline: {base.get('deadline')}\n"
            f"Current title: {base.get('title')}\n"
            f"Current description: {base.get('description')}\n"
            + (f"Revision note (style request only):\n{_wrap(note)}" if note else "No revision note.")
        )
        result = self._call(_Draft, prompts.DRAFT, user)
        out = dict(base)
        title = result.title.strip()
        if len(title) >= 3:
            out["title"] = title[:150]
        if result.description.strip():
            out["description"] = result.description.strip()
        if note:
            if result.remove_budget:
                out.pop("budget", None)
            elif result.new_budget is not None:
                value = result.new_budget
                out["budget"] = int(value) if value == int(value) else value
            if result.remove_deadline:
                out.pop("deadline", None)
            elif result.new_deadline and _DATE_RE.match(result.new_deadline):
                out["deadline"] = f"{result.new_deadline}T12:00:00+00:00"
            if result.new_category:
                out["category"] = result.new_category
        return out

    # משווה הצעות לדרישות המודעה. נתוני ההצעות עטופים בתוחמות ומטופלים כנתונים לא מהימנים.
    def compare_proposals(self, job: dict, proposals: list[dict]) -> dict:
        job_part = {k: job.get(k) for k in ("title", "description", "category", "budget", "deadline")}
        proposal_parts = [
            {k: p.get(k) for k in ("id", "display_name", "price", "delivery_hours", "message",
                                   "bio", "categories", "portfolio_url")}
            for p in proposals
        ]
        user = (
            "Job ad:\n" + json.dumps(job_part, ensure_ascii=False)
            + "\nProposals:\n"
            + "\n".join(f"<proposal>{json.dumps(p, ensure_ascii=False)}</proposal>" for p in proposal_parts)
        )
        result = self._call(_Compare, prompts.COMPARE, user)
        return {
            "best_id": result.best_id,
            "best_reason": result.best_reason,
            "best_cons": result.best_cons,
            "ranking": [{"id": item.id, "reason": item.reason} for item in result.ranking],
        }

    # מפרשת טקסט חופשי כתשובה לשאלה ממתינה. פעולה שלא מורשית לסוג השאלה הופכת ל-"unclear".
    def interpret_response(self, kind: str, text: str, context: dict) -> dict:
        allowed = ALLOWED_ACTIONS.get(kind, ("off_topic", "unclear"))
        system = prompts.INTERPRET.format(
            kind=kind, actions="\n".join(f"- {prompts.ACTION_HELP[a]}" for a in allowed)
        )
        result = self._call(_Response, system, _wrap(text))
        if result.action not in allowed:
            return {"action": "unclear", "payload": {}}
        if result.action == "rewrite":
            return {"action": "rewrite", "payload": {"note": (result.note or text).strip()}}
        if result.action == "answer":
            return {"action": "answer", "payload": {"text": text}}
        return {"action": result.action, "payload": {}}
