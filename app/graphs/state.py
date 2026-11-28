"""ה-state של הגרף: המחברת שנשמרת בין הודעה להודעה.

כל מה שרשום כאן נשמר בבסיס הנתונים (ב-checkpoints), כך שאפשר להמשיך שיחה אחרי ניתוק.
אסור להכניס לכאן: קוקיס, טוקנים, כתובות מייל, או טקסט גולמי (לא מוסתר) של המשתמשת.
"""
import uuid
from typing import Annotated, TypedDict


# ממזגת רשימות הודעות לפי מזהה: הודעה שכבר קיימת (אותו id) לא מתווספת שוב. הודעה בלי id מקבלת id.
# צריך את זה כי כשתת-גרף מסיים, הוא מחזיר את כל רשימת ההודעות שלו, וגרף האב היה מוסיף אותה שוב ויוצר כפילויות.
def add_messages_by_id(left: list[dict] | None, right: list[dict] | None) -> list[dict]:
    merged = [dict(m) if "id" in m else {**m, "id": uuid.uuid4().hex} for m in (left or [])]
    seen = {m["id"] for m in merged}
    for message in right or []:
        if "id" not in message:
            message = {**message, "id": uuid.uuid4().hex}
        if message["id"] in seen:
            continue
        merged.append(dict(message))
        seen.add(message["id"])
    return merged


# מבנה המידע ששמור לכל שיחה (thread). הערך total=False אומר שלא כל השדות חייבים להיות קיימים.
class State(TypedDict, total=False):
    # --- משותף לכל הזרימות ---
    user_id: str
    flow: str  # post_job או choose_designer
    intent: str
    # רשימת ההודעות. כל הודעה חדשה מתווספת לרשימה (ולא מחליפה אותה), בלי כפילויות.
    messages: Annotated[list[dict], add_messages_by_id]  # {"id", "role": "user"|"assistant", "text"}
    offtopic_streak: int  # כמה הודעות "לא קשור" ברצף
    notice: str  # "" או קוד, למשל "text_blocked"
    task_status: str  # active | done | cancelled

    # --- זרימת פרסום מודעה ---
    extracted: dict  # השדות שחולצו מהטקסט
    missing: list[str]  # שדות חובה שעדיין חסרים
    draft: dict  # הטיוטה הנוכחית של המודעה
    revision_count: int  # כמה פעמים ביקשו ניסוח מחדש
    decision: dict  # ההחלטה האחרונה: {"action": str, "payload": dict}
    publish_attempt_started_at: str  # מתי התחיל ניסיון הפרסום (לבדיקת כפילות)
    publish_error: str  # "" או "uncertain" או "rejected:<הודעה>"
    published_job: dict  # המודעה שפורסמה

    # --- זרימת בחירת גרפיקאית ---
    open_jobs: list[dict]  # המודעות הפתוחות של המשתמשת (תקציר)
    job_id: str  # המודעה שנבחרה
    job: dict  # פרטי המודעה שנבחרה
    proposals: list[dict]  # ההצעות הממתינות (תקציר, אחרי הסתרת פרטי קשר)
    analysis: dict  # תוצאת ההשוואה: best_id, best_reason, best_cons, ranking
    chosen_id: str  # ההצעה שנבחרה
    accept_result: str  # "" | accepted | stale | uncertain | rejected:<הודעה>
    reject_results: dict  # {"rejected": [שמות], "failed": [שמות]}
