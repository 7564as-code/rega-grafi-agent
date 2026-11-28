"""שכבת השירות: הלוגיקה של ה-endpoints (נפתחת בלי תלות ב-FastAPI או בשרת מסוים).

שרת הפיתוח (dev_server.py) ובהמשך שרת FastAPI עוטפים את השירות הזה בלבד. הוא מממש את החוזה שאושר (סעיף 16.5):
  start_thread(user_id, text)            <- POST /agent/threads
  send(user_id, thread_id, body)         <- POST /agent/threads/{id}/messages   (טקסט או החלטה)
  get_thread(user_id, thread_id)         <- GET  /agent/threads/{id}

מה השירות שומר:
- בעלות: רק מי שפתחה שיחה רשאית לגשת אליה.
- סדר בקשות: בקשה על שיחה שכבר רצה נדחית (BUSY), כדי לא להריץ פעולה חיצונית פעמיים.
- הסתרת פרטי קשר בכל טקסט שנכנס, ומגבלת אורך.
- מגבלת שיחות חדשות ליום, וחסימת טקסט חופשי אחרי "לא קשור" ברצף. כפתורים לא נחסמים לעולם.
- אישור פעולה חיצונית רק בכפתור: טקסט חופשי יכול לבקש ניסוח מחדש, לבטל או לענות על שאלה, אבל לא לאשר.

הערה: במימוש הזה המצב (רשימת השיחות, המונים, ההיסטוריה) בזיכרון. במימוש הסופי הם נשמרים ב-Postgres.
"""
import threading
import uuid
from dataclasses import dataclass, field
from datetime import date

from langgraph.types import Command

from app import messages
from app.deps import Deps
from app.gemini_llm import LlmUnavailable
from app.graphs.view import read_thread
from app.sanitize import sanitize_text

# פעולות שמותר לבצע מטקסט חופשי (לא כוללות אישור או כל פעולה חיצונית).
TYPED_ACTIONS = {"rewrite", "cancel", "answer"}
# סוגי שאלות שאפשר לענות עליהן בהקלדה. כל השאר (בחירות ואישורים) רק בכפתור.
TYPED_KINDS = {"approve_ad", "ask_missing"}


# שגיאה שהשירות מחזיר ללקוח: סטטוס HTTP, קוד, והודעה בעברית.
class ServiceError(Exception):
    # detail: פירוט טכני אופציונלי (למשל הסיבה לכשל של המודל). שרת הפיתוח מציג אותו, שרת פרודקשן לא יציג.
    def __init__(self, status: int, code: str, message: str, detail: str | None = None):
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.detail = detail


# מנסחת פירוט טכני קצר מהסיבה האמיתית לכשל של המודל (סוג השגיאה והתחלת ההודעה, בלי תוכן שיחה).
def _llm_detail(error: Exception) -> str:
    cause = error.__cause__ or error
    return f"{type(cause).__name__}: {str(cause)[:240]}"


# בונה את שגיאת השירות לכשל של המודל. מכסת שימוש שנוצלה (429) מקבלת קוד והודעה משלה, כי המתנה של שניות לא תעזור.
def _llm_service_error(error: Exception) -> "ServiceError":
    detail = _llm_detail(error)
    if "429" in detail or "RESOURCE_EXHAUSTED" in detail:
        return ServiceError(429, "LLM_QUOTA", "השימוש במודל הגיע למכסה זמנית, אפשר לנסות שוב בעוד כמה דקות", detail=detail)
    return ServiceError(503, "LLM_UNAVAILABLE", "המודל לא זמין כרגע, אפשר לנסות שוב בעוד רגע", detail=detail)


# מידע על שיחה אחת: של מי היא, האם היא רצה עכשיו, מונה "לא קשור" ברצף, וההיסטוריה להצגה.
@dataclass
class ThreadRecord:
    thread_id: str
    user_id: str
    streak: int = 0
    busy: bool = False
    transcript: list = field(default_factory=list)  # [{"role", "text"}]
    seen_ids: set = field(default_factory=set)  # מזהי הודעות סוכן שכבר הוצגו


# השירות עצמו.
class AgentService:
    # מקבל את התלויות ואת הגרף המוכן.
    def __init__(self, deps: Deps, graph):
        self.deps = deps
        self.graph = graph
        self.settings = deps.settings
        self.threads: dict[str, ThreadRecord] = {}
        self.daily_new_threads: dict[tuple, int] = {}
        self._guard = threading.Lock()

    # מאפס את כל השיחות והמונים (להדגמה ובדיקות).
    def reset(self) -> None:
        with self._guard:
            self.threads.clear()
            self.daily_new_threads.clear()

    # ---- עזרים ------------------------------------------------------------

    # ההגדרה של שיחה בגרף: ה-thread_id הוא מזהה השיחה.
    def _config(self, thread_id: str) -> dict:
        return {"configurable": {"thread_id": thread_id}}

    # מנקה ובודק טקסט נכנס: לא ריק, לא ארוך מדי, ופרטי קשר מוסתרים.
    def _clean(self, text) -> str:
        text = (text or "").strip() if isinstance(text, str) else ""
        if not text:
            raise ServiceError(400, "VALIDATION_ERROR", "אפשר לכתוב כמה מילים ולשלוח")
        limit = self.settings.max_message_chars
        if limit and len(text) > limit:
            raise ServiceError(400, "VALIDATION_ERROR", f"ההודעה קצת ארוכה, אפשר לקצר אותה (עד {limit} תווים)")
        return sanitize_text(text)

    # מסתירה פרטי קשר בכל מחרוזת בתוך מטען של החלטה (למשל הערת ניסוח או עריכה ידנית).
    def _sanitize_payload(self, value):
        if isinstance(value, str):
            return sanitize_text(value)
        if isinstance(value, dict):
            return {k: self._sanitize_payload(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._sanitize_payload(v) for v in value]
        return value

    # מחזירה את רשומת השיחה אם היא קיימת והמשתמשת היא הבעלים. אחרת 404 או 403.
    def _owned(self, user_id: str, thread_id: str) -> ThreadRecord:
        record = self.threads.get(thread_id)
        if record is None:
            raise ServiceError(404, "NOT_FOUND", "לא מצאתי את השיחה")
        if record.user_id != user_id:
            raise ServiceError(403, "FORBIDDEN", "השיחה הזאת שייכת למשתמשת אחרת, ולכן אי אפשר לפתוח אותה")
        return record

    # מריצה את הגרף עם נעילה: שיחה שכבר רצה נדחית (BUSY). כשל של המודל הופך ל-503.
    def _invoke(self, record: ThreadRecord, payload) -> None:
        with self._guard:
            if record.busy:
                raise ServiceError(409, "BUSY", "עוד רגע, הפעולה הקודמת עדיין מסתיימת. אפשר לנסות שוב בעוד שנייה")
            record.busy = True
        try:
            self.graph.invoke(payload, self._config(record.thread_id))
        except LlmUnavailable as error:
            raise _llm_service_error(error) from error
        finally:
            record.busy = False

    # מסנכרנת את הודעות הסוכן החדשות מהגרף להיסטוריה, ומחזירה את החדשות.
    def _sync(self, record: ThreadRecord, view) -> list[dict]:
        new = []
        for message in view.values.get("messages", []):
            if message["role"] == "assistant" and message["id"] not in record.seen_ids:
                record.seen_ids.add(message["id"])
                item = {"role": "assistant", "text": message["text"]}
                record.transcript.append(item)
                new.append(item)
        return new

    # בונה את התשובה בפורמט החוזה: הודעות חדשות, ההחלטה הממתינה, סטטוס המשימה, והודעת מערכת.
    def _response(self, record: ThreadRecord, local_replies: list[dict] | None = None) -> dict:
        view = read_thread(self.graph, self._config(record.thread_id))
        replies = (local_replies or []) + self._sync(record, view)
        blocked = record.streak >= self.settings.max_offtopic_streak
        return {
            "data": {
                "thread_id": record.thread_id,
                "task_status": view.values.get("task_status", "active"),
                "replies": replies,
                "pending_action": view.pending,
                "notice": messages.TEXT_BLOCKED_NOTICE if blocked else None,
            }
        }

    # מוסיפה הודעה מקומית (שלא מהגרף) להיסטוריה, ומחזירה אותה.
    def _local(self, record: ThreadRecord, role: str, text: str) -> dict:
        item = {"role": role, "text": text}
        record.transcript.append(item)
        return item

    # ---- ה-endpoints --------------------------------------------------------

    # פותחת שיחה חדשה (משימה חדשה) עם ההודעה הראשונה. כפופה למגבלת שיחות חדשות ליום.
    def start_thread(self, user_id: str, text) -> dict:
        text = self._clean(text)
        key = (user_id, date.today().isoformat())
        with self._guard:
            if self.daily_new_threads.get(key, 0) >= self.settings.max_new_threads_per_day:
                raise ServiceError(429, "LIMIT_REACHED", "הגעתם למספר השיחות החדשות להיום. אפשר להמשיך מחר")
            self.daily_new_threads[key] = self.daily_new_threads.get(key, 0) + 1

        record = ThreadRecord(thread_id=str(uuid.uuid4()), user_id=user_id)
        self.threads[record.thread_id] = record
        self._local(record, "user", text)
        try:
            self._invoke(record, {"user_id": user_id, "messages": [{"role": "user", "text": text}]})
        except ServiceError:
            # שיחה שנכשלה בהתחלה (למשל המודל לא זמין) לא נספרת במכסה.
            with self._guard:
                self.daily_new_threads[key] -= 1
                self.threads.pop(record.thread_id, None)
            raise
        self._after_text_run(record)
        return self._response(record)

    # שולחת הודעה לשיחה קיימת: טקסט חופשי או החלטה (לחיצה על כפתור).
    def send(self, user_id: str, thread_id: str, body: dict) -> dict:
        record = self._owned(user_id, thread_id)
        kind = (body or {}).get("type")
        if kind == "decision":
            return self._decision(record, body)
        if kind == "text":
            return self._text(record, self._clean(body.get("text")))
        raise ServiceError(400, "VALIDATION_ERROR", "type צריך להיות text או decision")

    # קוראת שיחה: היסטוריה, סטטוס, והחלטה ממתינה (לשחזור הצ'אט אחרי רענון).
    def get_thread(self, user_id: str, thread_id: str) -> dict:
        record = self._owned(user_id, thread_id)
        view = read_thread(self.graph, self._config(thread_id))
        self._sync(record, view)
        return {
            "data": {
                "thread_id": thread_id,
                "flow": view.values.get("flow"),
                "task_status": view.values.get("task_status", "active"),
                "history": list(record.transcript),
                "pending_action": view.pending,
            }
        }

    # ---- פנימי ----------------------------------------------------------------

    # אחרי הרצה שהתחילה מטקסט חדש: מעדכנת את מונה "לא קשור" ברצף לפי מה שהגרף קבע.
    def _after_text_run(self, record: ThreadRecord) -> None:
        view = read_thread(self.graph, self._config(record.thread_id))
        if view.pending is None:
            record.streak = view.values.get("offtopic_streak", 0)

    # מטפלת בהחלטה (כפתור): בודקת שהשאלה עדיין ממתינה, שהפעולה מותרת, ממשיכה את הגרף.
    def _decision(self, record: ThreadRecord, body: dict) -> dict:
        view = read_thread(self.graph, self._config(record.thread_id))
        if view.pending is None or view.pending["interrupt_id"] != body.get("interrupt_id"):
            raise ServiceError(409, "STALE_INTERRUPT", "המצב השתנה בינתיים, אני מציג את העדכני")
        action = body.get("action")
        if action not in view.pending["allowed_actions"]:
            raise ServiceError(400, "VALIDATION_ERROR", "הפעולה אינה מותרת בשלב הזה")
        payload = self._sanitize_payload(body.get("payload") or {})
        record.streak = 0
        self._invoke(record, Command(resume={"action": action, "payload": payload}))
        return self._response(record)

    # מטפלת בטקסט חופשי: משימה שנגמרה נדחית, חסימה אחרי "לא קשור" ברצף, ואחרת מנתבת לפי מצב השיחה.
    def _text(self, record: ThreadRecord, text: str) -> dict:
        view = read_thread(self.graph, self._config(record.thread_id))
        if view.values.get("task_status") in ("done", "cancelled"):
            raise ServiceError(409, "TASK_FINISHED", "סיימנו, אפשר להתחיל שיחה חדשה")
        if record.streak >= self.settings.max_offtopic_streak:
            raise ServiceError(429, "TEXT_BLOCKED", messages.TEXT_BLOCKED_NOTICE)

        self._local(record, "user", text)

        if view.pending is None:  # אין שאלה ממתינה: ההודעה הולכת לניתוב בגרף
            self._invoke(record, {"user_id": record.user_id, "messages": [{"role": "user", "text": text}]})
            self._after_text_run(record)
            return self._response(record)

        kind = view.pending["kind"]
        if kind not in TYPED_KINDS:  # בחירות ואישורים רק בכפתור
            return self._response(record, [self._local(record, "assistant", messages.BUTTONS_ONLY)])

        try:
            result = self.deps.llm.interpret_response(kind, text, {})
        except LlmUnavailable as error:
            raise _llm_service_error(error) from error

        action = result["action"]
        if action == "off_topic":
            record.streak += 1
            return self._response(record, [self._local(record, "assistant", messages.OFF_TOPIC_REPLY)])
        if action in TYPED_ACTIONS and action in view.pending["allowed_actions"]:
            record.streak = 0
            self._invoke(record, Command(resume={"action": action, "payload": result.get("payload", {})}))
            return self._response(record)
        reply = messages.BUTTONS_ONLY if action in ("approve", "retry") else messages.UNCLEAR_ANSWER
        return self._response(record, [self._local(record, "assistant", reply)])
