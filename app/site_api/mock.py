"""תחליף בזיכרון ל-API של האתר (לבדיקות ולהרצה מקומית; שום דבר לא מתפרסם באמת).

המשתמשת מזוהה לפי משתנה ההקשר של הקוקי, כמו שה-API האמיתי מזהה לפי קוקיס.
אפשר להפעיל כשל חד-פעמי כדי לדמות תשובות שאבדו:
  fail_mode = "timeout_before_create"  - בקשת יצירת מודעה לא הגיעה לאתר
  fail_mode = "timeout_after_create"   - המודעה נוצרה, אבל התשובה אבדה
  fail_mode = "reject"                 - האתר דוחה יצירת מודעה (400)
  fail_mode = "timeout_before_decide"  - בקשת אישור/דחיית הצעה לא הגיעה לאתר
  fail_mode = "timeout_after_decide"   - ההחלטה על ההצעה נשמרה, אבל התשובה אבדה
"""
import copy
import uuid
from datetime import datetime, timezone
from typing import Callable

from app.context import request_cookie
from app.site_api.base import SiteApiAmbiguous, SiteApiError
from app.validation import validate_ad


# מחזירה את הזמן הנוכחי ב-UTC (ברירת המחדל של השעון).
def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# מזהה את המשתמשת מתוך הקוקי של הבקשה (בפורמט mock_user=...). בלי קוקי: שגיאת 401.
def _current_user() -> str:
    cookie = request_cookie.get()
    if "mock_user=" not in cookie:
        raise SiteApiError(401, "UNAUTHORIZED", "You must be signed in")
    return cookie.split("mock_user=")[-1].split(";")[0]


# ה-API המזויף: שומר מודעות והצעות בזיכרון, ומאפשר להפעיל כשלים לבדיקות.
class MockSiteApi:
    # יוצרת mock ריק. המונים סופרים כמה פעמים נקראו פעולות שמשנות מצב, fail_mode מפעיל כשל חד-פעמי.
    def __init__(self, now: Callable[[], datetime] = _utcnow):
        self.now = now
        self.jobs: list[dict] = []
        self.proposals: list[dict] = []
        self.create_calls = 0
        self.decide_calls = 0
        self.fail_mode: str | None = None

    # ---- עזרים לבדיקות: הכנסת נתונים ישירות ----------------------------

    # מוסיפה מודעה ישירות (בלי ולידציה ובלי כשלים), לצורך הכנת תרחיש בבדיקה.
    def seed_job(self, owner_id: str, title: str = "לוגו לחנות פרחים", category: str = "logo",
                 budget=800, deadline: str | None = None, status: str = "open",
                 description: str = "לוגו לחנות פרחים") -> dict:
        job = {
            "id": str(uuid.uuid4()), "owner_id": owner_id, "title": title, "description": description,
            "category": category, "budget": budget, "deadline": deadline, "status": status,
            "created_at": self.now().isoformat(),
        }
        self.jobs.append(job)
        return job

    # מוסיפה הצעה למודעה ישירות, לצורך הכנת תרחיש בבדיקה.
    def seed_proposal(self, job_id: str, display_name: str | None, price=None, delivery_hours=None,
                      message: str = "", bio: str | None = None, categories: list | None = None,
                      portfolio_url: str | None = None, status: str = "pending") -> dict:
        designer_id = str(uuid.uuid4())
        proposal = {
            "id": str(uuid.uuid4()), "job_id": job_id, "designer_id": designer_id, "message": message,
            "price": price, "delivery_hours": delivery_hours, "status": status,
            "created_at": self.now().isoformat(),
            "designer": {
                "id": designer_id, "display_name": display_name, "bio": bio,
                "categories": categories or [], "availability": "available", "logo_url": None,
                "portfolio_url": portfolio_url,
            },
        }
        self.proposals.append(proposal)
        return proposal

    # ---- מודעות --------------------------------------------------------

    # יוצרת מודעה בשם המשתמשת הנוכחית, או מדמה כשל לפי fail_mode. מוודאת תקינות כמו האתר.
    def create_job(self, fields: dict) -> dict:
        owner_id = _current_user()
        self.create_calls += 1
        mode = self.fail_mode if self.fail_mode in ("timeout_before_create", "timeout_after_create", "reject") else None
        if mode:
            self.fail_mode = None

        if mode == "timeout_before_create":
            raise SiteApiAmbiguous("timeout")
        if mode == "reject":
            raise SiteApiError(400, "VALIDATION_ERROR", "Mock rejected the job")
        errors = validate_ad(fields, self.now())
        if errors:
            raise SiteApiError(400, "VALIDATION_ERROR", "; ".join(errors))

        job = {
            "id": str(uuid.uuid4()),
            "owner_id": owner_id,
            "title": fields["title"],
            "description": fields["description"],
            "category": fields["category"],
            "budget": fields.get("budget"),
            "deadline": fields.get("deadline"),
            "status": "open",
            "created_at": self.now().isoformat(),
        }
        self.jobs.append(job)
        if mode == "timeout_after_create":
            raise SiteApiAmbiguous("timeout")
        return dict(job)

    # מחזירה עותקים של המודעות של משתמשת מסוימת.
    def list_jobs_for_owner(self, owner_id: str) -> list[dict]:
        return [dict(job) for job in self.jobs if job["owner_id"] == owner_id]

    # מחזירה עותקים של המודעות הפתוחות של משתמשת מסוימת.
    def list_open_jobs_for_owner(self, owner_id: str) -> list[dict]:
        return [dict(job) for job in self.jobs if job["owner_id"] == owner_id and job["status"] == "open"]

    # ---- הצעות ---------------------------------------------------------

    # מחזירה את כל ההצעות למודעה. רק בעלת המודעה רשאית, אחרת 404 (כמו באתר).
    def list_proposals(self, job_id: str) -> list[dict]:
        user = _current_user()
        job = next((j for j in self.jobs if j["id"] == job_id), None)
        if job is None or job["owner_id"] != user:
            raise SiteApiError(404, "NOT_FOUND", "Job not found")
        return [copy.deepcopy(p) for p in self.proposals if p["job_id"] == job_id]

    # מאשרת או דוחה הצעה. רק בעלת המודעה, ורק הצעה שעדיין ממתינה (אחרת 409). מדמה כשלים לפי fail_mode.
    def decide_proposal(self, proposal_id: str, status: str) -> dict:
        user = _current_user()
        self.decide_calls += 1
        mode = self.fail_mode if self.fail_mode in ("timeout_before_decide", "timeout_after_decide") else None
        if mode:
            self.fail_mode = None

        proposal = next((p for p in self.proposals if p["id"] == proposal_id), None)
        if proposal is None:
            raise SiteApiError(404, "NOT_FOUND", "Proposal not found")
        job = next(j for j in self.jobs if j["id"] == proposal["job_id"])
        if job["owner_id"] != user:
            raise SiteApiError(403, "FORBIDDEN", "Only the job owner can accept or reject a proposal")
        if proposal["status"] != "pending":
            raise SiteApiError(409, "ALREADY_DECIDED", "This proposal was already accepted or rejected")

        if mode == "timeout_before_decide":
            raise SiteApiAmbiguous("timeout")
        proposal["status"] = status
        if mode == "timeout_after_decide":
            raise SiteApiAmbiguous("timeout")
        return copy.deepcopy(proposal)
