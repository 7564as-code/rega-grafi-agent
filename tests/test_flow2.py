"""בדיקות של זרימה 2 (בחירת גרפיקאית).

מריצות את הגרף האמיתי עם mock של האתר ו-fake LLM. הן בודקות את הקוד שלנו: הענפים לפי מספר
ההצעות, ה-interrupts, ההגנות מנתונים מיושנים ומפעולה כפולה, ושאין פעולה בלי אישור מפורש.
"""
import unittest

from app import messages
from tests.test_flow1 import COOKIE, Harness, assistant_texts, pending

TEXT = "תעזרי לי לבחור גרפיקאית מההצעות"


# מכינה בדיקה עם מודעה פתוחה אחת של user-1 ומחזירה (harness, מודעה).
def with_job(**job_fields):
    h = Harness()
    job = h.site.seed_job("user-1", **job_fields)
    return h, job


class ChooseDesignerFlowTests(unittest.TestCase):
    # מוודאת שכשאין מודעות פתוחות מקבלים הודעה והשיחה נסגרת.
    def test_no_open_jobs(self):
        h = Harness()
        out = h.say(TEXT)
        self.assertEqual(assistant_texts(out)[-1], messages.NO_OPEN_JOBS)
        self.assertEqual(out["task_status"], "done")

    # מוודאת שמודעה של משתמשת אחרת או סגורה לא מוצגת.
    def test_other_users_and_closed_jobs_are_not_listed(self):
        h = Harness()
        h.site.seed_job("user-2")
        h.site.seed_job("user-1", status="closed")
        out = h.say(TEXT)
        self.assertEqual(assistant_texts(out)[-1], messages.NO_OPEN_JOBS)

    # ענף "אין הצעות": הודעה וסיום, בלי interrupt.
    def test_branch_no_proposals(self):
        h, job = with_job(title="לוגו")
        out = h.say(TEXT)
        self.assertNotIn("__interrupt__", out)
        self.assertEqual(assistant_texts(out)[-1], messages.no_proposals("לוגו"))
        self.assertEqual(out["task_status"], "done")

    # ענף "הצעה אחת": ניתוח בלי דירוג, אישור רק אחרי בחירה בכפתור, ובלי שאלת דחייה (אין עוד הצעות).
    def test_branch_single_proposal(self):
        h, job = with_job()
        proposal = h.site.seed_proposal(job["id"], "דנה", price=700, delivery_hours=48, categories=["logo"])
        out = h.say(TEXT)

        question = pending(out)
        self.assertEqual(question["kind"], "select_designer")
        self.assertEqual(question["data"]["analysis"]["ranking"], [])
        self.assertEqual(h.site.decide_calls, 0, "nothing may be sent before the selection")

        out = h.decide("select", {"proposal_id": proposal["id"]})
        self.assertEqual(h.site.proposals[0]["status"], "accepted")
        self.assertEqual(out["task_status"], "done")
        self.assertNotIn("__interrupt__", out)

    # ענף "כמה הצעות": המלצה, חסרונות ודירוג של כולן, ובחירה של משתמשת אחרת מההמלצה.
    def test_branch_many_proposals_user_can_override_recommendation(self):
        h, job = with_job(budget=800, category="logo")
        best = h.site.seed_proposal(job["id"], "דנה", price=700, delivery_hours=48, categories=["logo"])
        other = h.site.seed_proposal(job["id"], "רוני", price=1200, delivery_hours=24, categories=["flyer"])
        h.site.seed_proposal(job["id"], "נועה", price=None, delivery_hours=None)

        out = h.say(TEXT)
        question = pending(out)
        analysis = question["data"]["analysis"]
        self.assertEqual(analysis["best_id"], best["id"])
        self.assertEqual({r["id"] for r in analysis["ranking"]} | {analysis["best_id"]},
                         {p["id"] for p in h.site.proposals})
        self.assertIn(messages.NOT_SPECIFIED, assistant_texts(h.view())[-1])
        self.assertEqual(h.site.decide_calls, 0)

        out = h.decide("select", {"proposal_id": other["id"]})
        statuses = {p["id"]: p["status"] for p in h.site.proposals}
        self.assertEqual(statuses[other["id"]], "accepted")
        self.assertEqual(statuses[best["id"]], "pending", "the others stay pending until separately approved")
        self.assertEqual(h.site.decide_calls, 1)
        self.assertEqual(pending(out)["kind"], "reject_others")

    # דחיית שאר ההצעות אחרי אישור נפרד.
    def test_reject_others_after_separate_approval(self):
        h, job = with_job()
        a = h.site.seed_proposal(job["id"], "דנה", price=700)
        b = h.site.seed_proposal(job["id"], "רוני", price=900)
        c = h.site.seed_proposal(job["id"], "נועה", price=950)
        h.say(TEXT)
        out = h.decide("select", {"proposal_id": a["id"]})
        self.assertEqual(pending(out)["data"]["count"], 2)

        out = h.decide("reject_others")
        statuses = {p["id"]: p["status"] for p in h.site.proposals}
        self.assertEqual(statuses, {a["id"]: "accepted", b["id"]: "rejected", c["id"]: "rejected"})
        self.assertEqual(out["task_status"], "done")

    # המשתמשת בוחרת להשאיר את שאר ההצעות: הן נשארות ממתינות.
    def test_keep_others(self):
        h, job = with_job()
        a = h.site.seed_proposal(job["id"], "דנה", price=700)
        b = h.site.seed_proposal(job["id"], "רוני", price=900)
        h.say(TEXT)
        h.decide("select", {"proposal_id": a["id"]})
        out = h.decide("keep_others")
        self.assertEqual(h.site.proposals[1]["status"], "pending")
        self.assertEqual(out["task_status"], "done")

    # כמה מודעות פתוחות: שואלים באיזו, ומזהה שלא ברשימה (של מישהי אחרת) לא מתקבל.
    def test_choose_between_jobs_and_reject_foreign_job_id(self):
        h = Harness()
        first = h.site.seed_job("user-1", title="א")
        second = h.site.seed_job("user-1", title="ב")
        foreign = h.site.seed_job("user-2", title="של מישהי אחרת")
        h.site.seed_proposal(second["id"], "דנה", price=700)

        out = h.say(TEXT)
        self.assertEqual(pending(out)["kind"], "choose_job")

        out = h.decide("choose_job", {"job_id": foreign["id"]})
        self.assertEqual(pending(out)["kind"], "choose_job", "a job that is not hers is not accepted")

        out = h.decide("choose_job", {"job_id": second["id"]})
        self.assertEqual(pending(out)["kind"], "select_designer")

    # ביטול בבחירה: שום פעולה לא נשלחת לאתר.
    def test_cancel_at_selection_sends_nothing(self):
        h, job = with_job()
        h.site.seed_proposal(job["id"], "דנה", price=700)
        h.say(TEXT)
        out = h.decide("cancel")
        self.assertEqual(out["task_status"], "cancelled")
        self.assertEqual(h.site.decide_calls, 0)

    # בחירה עם מזהה הצעה לא קיים: הודעה וחזרה לבחירה, בלי שליחה.
    def test_invalid_selection_is_refused(self):
        h, job = with_job()
        h.site.seed_proposal(job["id"], "דנה", price=700)
        h.say(TEXT)
        out = h.decide("select", {"proposal_id": "not-a-real-id"})
        self.assertEqual(pending(out)["kind"], "select_designer")
        self.assertIn(messages.SELECT_INVALID, assistant_texts(h.view()))
        self.assertEqual(h.site.decide_calls, 0)

    # נתונים מיושנים: ההצעה טופלה בינתיים, ולכן לא שולחים אישור.
    def test_stale_proposal_is_not_accepted(self):
        h, job = with_job()
        proposal = h.site.seed_proposal(job["id"], "דנה", price=700)
        h.say(TEXT)
        proposal["status"] = "rejected"
        out = h.decide("select", {"proposal_id": proposal["id"]})
        self.assertEqual(assistant_texts(out)[-1], messages.ACCEPT_STALE)
        self.assertEqual(h.site.decide_calls, 0)

    # תשובת האתר אבדה אחרי שההצעה אושרה: מזהים הצלחה ולא שולחים שוב.
    def test_lost_response_after_accept_is_verified(self):
        h, job = with_job()
        a = h.site.seed_proposal(job["id"], "דנה", price=700)
        h.site.seed_proposal(job["id"], "רוני", price=900)
        h.say(TEXT)
        h.site.fail_mode = "timeout_after_decide"
        out = h.decide("select", {"proposal_id": a["id"]})
        self.assertEqual(h.site.decide_calls, 1)
        self.assertEqual(h.site.proposals[0]["status"], "accepted")
        self.assertEqual(pending(out)["kind"], "reject_others")

    # כשל לא ברור בלי שההצעה אושרה: שואלים לפני ניסיון חוזר, ואחרי אישור הניסיון מצליח.
    def test_unclear_failure_asks_before_retry(self):
        h, job = with_job()
        a = h.site.seed_proposal(job["id"], "דנה", price=700)
        h.say(TEXT)
        h.site.fail_mode = "timeout_before_decide"
        out = h.decide("select", {"proposal_id": a["id"]})
        self.assertEqual(pending(out)["kind"], "retry_accept")
        self.assertEqual(h.site.decide_calls, 1, "no automatic retry")

        out = h.decide("retry")
        self.assertEqual(h.site.proposals[0]["status"], "accepted")
        self.assertEqual(out["task_status"], "done")

    # פרטי קשר שגרפיקאית כתבה בהודעה מוסתרים לפני שהם נכנסים ל-state ולמודל.
    def test_designer_contact_details_are_masked(self):
        h, job = with_job()
        h.site.seed_proposal(job["id"], "דנה", price=700,
                             message="תתקשרי 052-1234567 או dana@example.com", bio="סטודיו 03-1234567")
        out = h.say(TEXT)
        stored = pending(out)["data"]["proposals"][0]
        self.assertNotIn("052-1234567", stored["message"])
        self.assertNotIn("dana@example.com", stored["message"])
        self.assertIn("[טלפון]", stored["message"])
        self.assertIn("[טלפון]", stored["bio"])

    # הקוקי לא נשמר ב-checkpoints גם בזרימה 2.
    def test_cookie_is_not_saved_in_flow_two(self):
        h, job = with_job()
        a = h.site.seed_proposal(job["id"], "דנה", price=700)
        h.say(TEXT)
        h.decide("select", {"proposal_id": a["id"]})
        stored = " ".join(repr(v) for v in h.saver.storage.values())
        self.assertNotIn("SECRET_SESSION_VALUE_987", stored)


if __name__ == "__main__":
    unittest.main()
