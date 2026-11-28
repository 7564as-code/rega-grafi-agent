"""הממשק מול ה-API של האתר "רגע גרפי".

כאן מוגדר מה הסוכן יכול לעשות באתר, ואילו שגיאות אפשריות.
גם ה-mock (לבדיקות) וגם הלקוח האמיתי (בעתיד) מממשים את אותו ממשק,
כך שאפשר להחליף ביניהם לפי משתנה סביבה.
"""
from typing import Protocol


# שגיאה ברורה מהאתר: הפעולה לא התבצעה (למשל 400 ולידציה, 401 לא מחוברת).
class SiteApiError(Exception):
    # שומרת את סטטוס ה-HTTP, את קוד השגיאה ואת ההודעה.
    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message


# שגיאה לא ברורה (timeout או תקלת רשת): לא יודעים אם הפעולה התבצעה באתר.
class SiteApiAmbiguous(Exception):
    pass


# מה שהסוכן יכול לבקש מהאתר.
class SiteApi(Protocol):
    # יוצרת מודעה (POST /api/jobs) בשם המשתמשת הנוכחית.
    def create_job(self, fields: dict) -> dict:
        ...

    # מחזירה את המודעות של משתמשת מסוימת (משמש לבדיקת כפילות לפני פרסום חוזר).
    def list_jobs_for_owner(self, owner_id: str) -> list[dict]:
        ...

    # מחזירה את המודעות הפתוחות (status=open) של משתמשת מסוימת.
    def list_open_jobs_for_owner(self, owner_id: str) -> list[dict]:
        ...

    # מחזירה את כל ההצעות למודעה (GET /api/jobs/{id}/proposals). מותר רק לבעלת המודעה.
    def list_proposals(self, job_id: str) -> list[dict]:
        ...

    # מאשרת או דוחה הצעה (PATCH /api/proposals/{id}) עם status של accepted או rejected.
    def decide_proposal(self, proposal_id: str, status: str) -> dict:
        ...
