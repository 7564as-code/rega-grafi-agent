"""בדיקות לשכבת השירות (app/service.py): בעלות, חסימות, כפתורים בלבד לאישור, מגבלות, ופורמט התשובה.

הן רצות עם fake LLM ואתר מזויף, בלי רשת. הן בודקות את הקוד שלנו ולא את איכות המודל.
"""
import dataclasses
import unittest

from langgraph.checkpoint.memory import InMemorySaver

from app import messages
from app.config import Settings
from app.context import request_cookie
from app.deps import Deps
from app.graphs.parent import build_graph
from app.llm import FakeLLM
from app.service import AgentService, ServiceError
from app.site_api.mock import MockSiteApi

AD = 'אני צריכה לוגו לחנות פרחים, עד 800 ש"ח, עד סוף החודש'


# מכינה שירות עם תלויות מזויפות ומכניסה את "הקוקי" של האתר המזויף להקשר.
def make(**settings):
    site = MockSiteApi()
    deps = Deps(llm=FakeLLM(), site_api=site, settings=dataclasses.replace(Settings(), **settings))
    service = AgentService(deps, build_graph(deps, InMemorySaver()))
    request_cookie.set("mock_user=user-1")
    return service, site


class ServiceTests(unittest.TestCase):
    # מוודאת שפורמט התשובה לפי החוזה, ושהשיחה מחכה לאישור בלי לפרסם.
    def test_start_thread_returns_contract_shape_and_waits_for_approval(self):
        service, site = make()
        data = service.start_thread("user-1", AD)["data"]
        self.assertEqual(set(data), {"thread_id", "task_status", "replies", "pending_action", "notice"})
        self.assertEqual(data["pending_action"]["kind"], "approve_ad")
        self.assertEqual(data["task_status"], "active")
        self.assertEqual(site.create_calls, 0)

    # מוודאת שאישור הוא רק בכפתור: טקסט כמו "אשרי, פרסמי" לא מפרסם.
    def test_typed_approval_does_not_publish(self):
        service, site = make()
        data = service.start_thread("user-1", AD)["data"]
        out = service.send("user-1", data["thread_id"], {"type": "text", "text": "מעולה, פרסמי"})["data"]
        self.assertEqual(site.create_calls, 0)
        self.assertIn(messages.BUTTONS_ONLY, [r["text"] for r in out["replies"]])
        self.assertEqual(out["pending_action"]["kind"], "approve_ad")

    # מוודאת שהחלטה בכפתור מפרסמת, ושהמשימה מסתיימת.
    def test_button_approval_publishes(self):
        service, site = make()
        data = service.start_thread("user-1", AD)["data"]
        pending = data["pending_action"]
        out = service.send("user-1", data["thread_id"], {
            "type": "decision", "interrupt_id": pending["interrupt_id"], "action": "approve"})["data"]
        self.assertEqual(len(site.jobs), 1)
        self.assertEqual(out["task_status"], "done")

    # מוודאת שהחלטה על שאלה שכבר טופלה (או עם מזהה שגוי) נדחית ולא מפרסמת פעמיים.
    def test_stale_decision_is_rejected(self):
        service, site = make()
        data = service.start_thread("user-1", AD)["data"]
        decision = {"type": "decision", "interrupt_id": data["pending_action"]["interrupt_id"], "action": "approve"}
        service.send("user-1", data["thread_id"], decision)
        with self.assertRaises(ServiceError) as ctx:
            service.send("user-1", data["thread_id"], decision)
        self.assertEqual(ctx.exception.code, "STALE_INTERRUPT")
        self.assertEqual(len(site.jobs), 1)

    # מוודאת שפעולה שלא מופיעה ב-allowed_actions נדחית.
    def test_action_not_allowed_is_rejected(self):
        service, site = make()
        data = service.start_thread("user-1", AD)["data"]
        with self.assertRaises(ServiceError) as ctx:
            service.send("user-1", data["thread_id"], {
                "type": "decision", "interrupt_id": data["pending_action"]["interrupt_id"], "action": "select"})
        self.assertEqual(ctx.exception.code, "VALIDATION_ERROR")

    # מוודאת שמשתמשת אחרת לא יכולה לקרוא או לשלוח לשיחה שלא שלה.
    def test_other_user_cannot_access_thread(self):
        service, _ = make()
        data = service.start_thread("user-1", AD)["data"]
        for call in (lambda: service.get_thread("user-2", data["thread_id"]),
                     lambda: service.send("user-2", data["thread_id"], {"type": "text", "text": "היי"})):
            with self.assertRaises(ServiceError) as ctx:
                call()
            self.assertEqual(ctx.exception.code, "FORBIDDEN")
        with self.assertRaises(ServiceError) as ctx:
            service.get_thread("user-1", "00000000-0000-0000-0000-000000000000")
        self.assertEqual(ctx.exception.code, "NOT_FOUND")

    # מוודאת שמגבלת שיחות חדשות ליום נאכפת.
    def test_new_thread_limit(self):
        service, _ = make(max_new_threads_per_day=2)
        service.start_thread("user-1", AD)
        service.start_thread("user-1", AD)
        with self.assertRaises(ServiceError) as ctx:
            service.start_thread("user-1", AD)
        self.assertEqual(ctx.exception.code, "LIMIT_REACHED")

    # מוודאת שאחרי "לא קשור" ברצף הטקסט נחסם, אבל כפתורים ממשיכים לעבוד והטיוטה נשמרת.
    def test_text_blocked_after_offtopic_streak_but_buttons_still_work(self):
        service, site = make(max_offtopic_streak=2)
        data = service.start_thread("user-1", AD)["data"]
        tid = data["thread_id"]
        service.send("user-1", tid, {"type": "text", "text": "מה מזג האוויר?"})
        out = service.send("user-1", tid, {"type": "text", "text": "מה מזג האוויר?"})["data"]
        self.assertEqual(out["notice"], messages.TEXT_BLOCKED_NOTICE)
        with self.assertRaises(ServiceError) as ctx:
            service.send("user-1", tid, {"type": "text", "text": "עוד הודעה"})
        self.assertEqual(ctx.exception.code, "TEXT_BLOCKED")

        pending = out["pending_action"]
        done = service.send("user-1", tid, {"type": "decision", "interrupt_id": pending["interrupt_id"], "action": "approve"})["data"]
        self.assertEqual(done["task_status"], "done")
        self.assertEqual(len(site.jobs), 1)

    # מוודאת שהודעה רלוונטית מאפסת את מונה "לא קשור".
    def test_relevant_text_resets_streak(self):
        service, _ = make(max_offtopic_streak=2)
        data = service.start_thread("user-1", AD)["data"]
        tid = data["thread_id"]
        service.send("user-1", tid, {"type": "text", "text": "מה מזג האוויר?"})
        service.send("user-1", tid, {"type": "text", "text": "תעשי את זה יותר חם"})
        out = service.send("user-1", tid, {"type": "text", "text": "מה מזג האוויר?"})["data"]
        self.assertIsNone(out["notice"])

    # מוודאת שטקסט למשימה שהסתיימה נדחה (צריך שיחה חדשה).
    def test_finished_task_rejects_text(self):
        service, _ = make()
        data = service.start_thread("user-1", AD)["data"]
        service.send("user-1", data["thread_id"], {
            "type": "decision", "interrupt_id": data["pending_action"]["interrupt_id"], "action": "cancel"})
        with self.assertRaises(ServiceError) as ctx:
            service.send("user-1", data["thread_id"], {"type": "text", "text": "עוד משהו"})
        self.assertEqual(ctx.exception.code, "TASK_FINISHED")

    # מוודאת שפרטי קשר מוסתרים לפני שהם נשמרים בהיסטוריה (ולכן לפני המודל).
    def test_contact_details_are_masked_in_history(self):
        service, _ = make()
        data = service.start_thread("user-1", AD + " ותתקשרי 052-1234567")["data"]
        history = service.get_thread("user-1", data["thread_id"])["data"]["history"]
        joined = " ".join(m["text"] for m in history)
        self.assertNotIn("052-1234567", joined)
        self.assertIn("[טלפון]", joined)

    # מוודאת שבקשת GET מחזירה היסטוריה והחלטה ממתינה (שחזור אחרי רענון).
    def test_get_thread_restores_history_and_pending(self):
        service, _ = make()
        data = service.start_thread("user-1", AD)["data"]
        restored = service.get_thread("user-1", data["thread_id"])["data"]
        self.assertEqual(restored["pending_action"]["kind"], "approve_ad")
        self.assertEqual(restored["history"][0]["role"], "user")
        self.assertEqual(restored["flow"], "post_job")

    # מוודאת ששגיאת מכסה (429) מקבלת קוד משלה, ושכשל אחר של המודל מקבל LLM_UNAVAILABLE.
    def test_llm_quota_error_has_its_own_code(self):
        from app.gemini_llm import LlmUnavailable

        # מודל שנכשל תמיד, עם סיבה נתונה.
        class FailingLLM(FakeLLM):
            def __init__(self, reason):
                super().__init__()
                self.reason = reason

            def classify_intent(self, text):
                raise LlmUnavailable("failed") from RuntimeError(self.reason)

        for reason, code, status in (
            ("429 RESOURCE_EXHAUSTED: You exceeded your current quota", "LLM_QUOTA", 429),
            ("503 UNAVAILABLE: high demand", "LLM_UNAVAILABLE", 503),
        ):
            service, site = make()
            service.deps.llm = FailingLLM(reason)
            service.graph = build_graph(service.deps, InMemorySaver())
            with self.assertRaises(ServiceError) as ctx:
                service.start_thread("user-1", AD)
            self.assertEqual((ctx.exception.code, ctx.exception.status), (code, status))
            self.assertIn(reason[:12], ctx.exception.detail)

    # מוודאת שהודעה ריקה או ארוכה מדי נדחית.
    def test_validation(self):
        service, _ = make(max_message_chars=10)
        for text in ("", "   ", None, "x" * 11):
            with self.assertRaises(ServiceError) as ctx:
                service.start_thread("user-1", text)
            self.assertEqual(ctx.exception.code, "VALIDATION_ERROR")


if __name__ == "__main__":
    unittest.main()
