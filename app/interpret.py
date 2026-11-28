"""הפיכת טקסט חופשי להחלטה, כשיש שאלה ממתינה.

כפתורים שולחים את ההחלטה ישירות (בלי מודל). רק טקסט שהמשתמשת מקלידה עובר כאן
דרך המודל, שמפרש מה היא התכוונה (אישור, עריכה, ניסוח מחדש, ביטול וכו').
הפעולות "off_topic" ו"unclear" לא ממשיכות את הגרף; את הטיפול בהן עושה מי שקורא לפונקציה.
"""
from app.llm import LLM


# מפרשת טקסט חופשי לפי סוג השאלה הממתינה, ומחזירה {"action": ..., "payload": {...}}.
def resume_value_from_text(llm: LLM, kind: str, text: str, context: dict | None = None) -> dict:
    return llm.interpret_response(kind, text, context or {})
