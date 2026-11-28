"""בדיקות של זרימה 1 (פרסום מודעה).

הבדיקות מריצות את הגרף האמיתי עם mock של ה-API של האתר ועם fake LLM.
הן בודקות את הקוד שלנו (ענפים, לולאות, interrupts, הגנות), ולא את האיכות של מודל אמיתי.
"""
import dataclasses
import unittest
from datetime import datetime, timezone

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app import messages
from app.config import Settings
from app.context import request_cookie
from app.deps import Deps
from app.graphs.parent import build_graph
from app.graphs.view import read_thread
from app.llm import FakeLLM
from app.site_api.mock import MockSiteApi

# שעון קבוע לבדיקות, כדי שתאריכים (כמו "סוף החודש") יהיו צפויים.
NOW = datetime(2026, 11, 23, 10, 0, tzinfo=timezone.utc)
# קוקי מדומה: הוא כולל "סוד" שמוודאים שלא נשמר בשום מקום.
COOKIE = "mock_user=user-1; secret_session=SECRET_SESSION_VALUE_987"
AD_TEXT = 'לוגו לחנות פרחים, עד 800 ש"ח, עד סוף החודש'


# כלי עזר לבדיקות: בונה גרף שלם עם תלויות מזויפות, ומאפשר לשלוח הודעות והחלטות.
class Harness:
    # בונה גרף חדש עם fake LLM, mock של האתר, ו-checkpointer בזיכרון. אפשר לדרוס הגדרות.
    def __init__(self, **settings):
        self.settings = dataclasses.replace(Settings(), **settings)
        self.llm = FakeLLM(now=lambda: NOW)
        self.site = MockSiteApi(now=lambda: NOW)
        self.saver = InMemorySaver()
        deps = Deps(llm=self.llm, site_api=self.site, settings=self.settings, now=lambda: NOW)
        self.graph = build_graph(deps, self.saver)

    # מריצה את הגרף עם הקוקי המדומה של המשתמשת (כמו בבקשה אמיתית), ומאפסת אותו בסוף.
    def _run(self, payload, thread: str):
        token = request_cookie.set(COOKIE)
        try:
            return self.graph.invoke(payload, {"configurable": {"thread_id": thread}})
        finally:
            request_cookie.reset(token)

    # קוראת את הערכים הנוכחיים של השיחה, גם כשתת-גרף עצור באמצע.
    def view(self, thread: str = "t1") -> dict:
        return read_thread(self.graph, {"configurable": {"thread_id": thread}}).values

    # שולחת הודעת טקסט של המשתמשת לשיחה.
    def say(self, text: str, thread: str = "t1"):
        return self._run(
            {"user_id": "user-1", "messages": [{"role": "user", "text": text}]}, thread
        )

    # שולחת החלטה (כמו לחיצה על כפתור) שממשיכה את הגרף מה-interrupt.
    def decide(self, action: str, payload: dict | None = None, thread: str = "t1"):
        return self._run(Command(resume={"action": action, "payload": payload or {}}), thread)


# מחזירה את השאלה הממתינה (תוכן ה-interrupt) מתוך תוצאת הרצה.
def pending(out: dict) -> dict:
    return out["__interrupt__"][0].value


# מחזירה את טקסטי ההודעות של הסוכן מתוך ערכי השיחה.
def assistant_texts(out: dict) -> list[str]:
    return [m["text"] for m in out["messages"] if m["role"] == "assistant"]


# בדיקות של זרימת פרסום המודעה.
class PostJobFlowTests(unittest.TestCase):
    # מוודאת שהמודעה מפורסמת רק אחרי אישור מפורש, ושהשדות חולצו נכון.
    def test_happy_path_publishes_only_after_explicit_approval(self):
        h = Harness()
        out = h.say(AD_TEXT)

        question = pending(out)
        self.assertEqual(question["kind"], "approve_ad")
        draft = question["data"]["draft"]
        self.assertEqual(draft["title"], "לוגו לחנות פרחים")
        self.assertEqual(draft["category"], "logo")
        self.assertEqual(draft["budget"], 800)
        self.assertTrue(draft["deadline"].startswith("2026-11-30"))
        self.assertEqual(h.site.create_calls, 0, "nothing may be sent before approval")

        out = h.decide("approve")
        self.assertEqual(h.site.create_calls, 1)
        self.assertEqual(len(h.site.jobs), 1)
        self.assertEqual(out["task_status"], "done")
        self.assertIn(h.site.jobs[0]["id"], assistant_texts(out)[-1])
        self.assertEqual(h.site.jobs[0]["owner_id"], "user-1")

    # מוודאת ששדה חובה חסר נשאל, ושהזרימה ממשיכה אחרי התשובה.
    def test_missing_field_is_asked_then_flow_continues(self):
        h = Harness()
        out = h.say("אני צריכה עיצוב לחנות פרחים")
        self.assertEqual(pending(out)["kind"], "ask_missing")
        self.assertEqual(pending(out)["data"]["missing"], ["category"])
        self.assertEqual(h.site.create_calls, 0)

        out = h.decide("answer", {"text": "לוגו"})
        self.assertEqual(pending(out)["kind"], "approve_ad")
        self.assertEqual(pending(out)["data"]["draft"]["category"], "logo")

    # מוודאת שביטול בזמן השאלה על שדה חסר לא מפרסם כלום.
    def test_cancel_while_asking_publishes_nothing(self):
        h = Harness()
        h.say("אני צריכה עיצוב לחנות פרחים")
        out = h.decide("cancel")
        self.assertEqual(out["task_status"], "cancelled")
        self.assertEqual(h.site.create_calls, 0)

    # מוודאת שלולאת הניסוח מחדש עובדת (הטיוטה מתעדכנת, הניסוחים נספרים), ושאפשר לבטל.
    def test_rewrite_loop_and_cancel(self):
        h = Harness(max_revisions_per_thread=2)
        out = h.say(AD_TEXT)
        self.assertEqual(pending(out)["data"]["revisions_left"], 2)

        out = h.decide("rewrite", {"note": "יותר חם"})
        question = pending(out)
        self.assertEqual(question["kind"], "approve_ad")
        self.assertIn("יותר חם", question["data"]["draft"]["description"])
        self.assertEqual(question["data"]["revisions_left"], 1)

        out = h.decide("cancel")
        self.assertEqual(out["task_status"], "cancelled")
        self.assertEqual(h.site.create_calls, 0)

    # מוודאת שבקשה לשנות תקציב בניסוח מחדש משנה את השדה, מודיעה על השינוי, ולא מפרסמת.
    def test_rewrite_can_change_budget_and_says_so(self):
        h = Harness()
        h.say(AD_TEXT)
        out = h.decide("rewrite", {"note": "תשנה את התקציב ל-900"})
        self.assertEqual(pending(out)["data"]["draft"]["budget"], 900)
        self.assertTrue(any("מ-800 ₪ ל-900 ₪" in t for t in assistant_texts(h.view())))
        self.assertEqual(h.site.create_calls, 0)
        h.decide("approve")
        self.assertEqual(h.site.jobs[0]["budget"], 900)

    # מוודאת ששינוי לערך לא תקין (מועד שעבר) נדחה, והטיוטה הקודמת נשארת.
    def test_rewrite_with_invalid_change_keeps_old_draft(self):
        h = Harness()
        before = pending(h.say(AD_TEXT))["data"]["draft"]
        out = h.decide("rewrite", {"note": "מועד 2020-01-01"})
        self.assertEqual(pending(out)["data"]["draft"], before)
        self.assertTrue(any("המועד צריך להיות בעתיד" in t for t in assistant_texts(h.view())))

    # מוודאת שאחרי תקרת הניסוחים מחדש הסוכן לא קורא למודל, ומציע עריכה ידנית או אישור.
    def test_rewrite_limit_is_enforced_without_calling_the_llm(self):
        h = Harness(max_revisions_per_thread=1)
        h.say(AD_TEXT)
        out = h.decide("rewrite", {"note": "א"})
        self.assertNotIn("rewrite", pending(out)["allowed_actions"])
        drafts_before = h.llm.calls.count("draft_ad")

        out = h.decide("rewrite", {"note": "ב"})
        self.assertIn(messages.REWRITE_LIMIT, assistant_texts(h.view()))
        self.assertEqual(h.llm.calls.count("draft_ad"), drafts_before)
        self.assertEqual(pending(out)["kind"], "approve_ad")

    # מוודאת שעריכה ידנית עוברת בדיקת תקינות, ושהיא לא נחשבת אישור לפרסום.
    def test_manual_edit_is_validated_and_still_needs_approval(self):
        h = Harness()
        h.say(AD_TEXT)

        out = h.decide("edit", {"fields": {"title": "קצר"[:2]}})
        self.assertTrue(any("הכותרת" in t for t in assistant_texts(h.view())))
        self.assertEqual(pending(out)["data"]["draft"]["title"], "לוגו לחנות פרחים")

        out = h.decide("edit", {"fields": {"title": "לוגו חדש לחנות"}})
        self.assertEqual(pending(out)["data"]["draft"]["title"], "לוגו חדש לחנות")
        self.assertEqual(h.site.create_calls, 0, "an edit is not an approval")

        h.decide("approve")
        self.assertEqual(h.site.jobs[0]["title"], "לוגו חדש לחנות")

    # מוודאת שפעולה לא מוכרת לא מפרסמת כלום, ושהמשתמשת מקבלת הודעה.
    def test_unknown_action_does_not_publish(self):
        h = Harness()
        h.say(AD_TEXT)
        out = h.decide("something_else")
        self.assertIn(messages.UNCLEAR_ANSWER, assistant_texts(h.view()))
        self.assertEqual(h.site.create_calls, 0)

    # מוודאת שכשהתשובה מהאתר אבדה אחרי שהמודעה נוצרה, לא נוצרת מודעה כפולה.
    def test_lost_response_after_create_does_not_duplicate(self):
        h = Harness()
        h.say(AD_TEXT)
        h.site.fail_mode = "timeout_after_create"
        out = h.decide("approve")
        self.assertEqual(len(h.site.jobs), 1)
        self.assertEqual(h.site.create_calls, 1)
        self.assertEqual(out["task_status"], "done")

    # מוודאת שכשל לא ברור (ללא מודעה שנוצרה) מבקש אישור לניסיון חוזר ולא מנסה לבד.
    def test_unclear_failure_asks_before_retrying(self):
        h = Harness()
        h.say(AD_TEXT)
        h.site.fail_mode = "timeout_before_create"
        out = h.decide("approve")
        self.assertEqual(pending(out)["kind"], "retry_publish")
        self.assertEqual(len(h.site.jobs), 0)
        self.assertEqual(h.site.create_calls, 1, "no automatic retry")

        out = h.decide("retry")
        self.assertEqual(len(h.site.jobs), 1)
        self.assertEqual(out["task_status"], "done")

    # מוודאת שאפשר לבטל במקום לנסות שוב אחרי כשל לא ברור.
    def test_unclear_failure_then_cancel(self):
        h = Harness()
        h.say(AD_TEXT)
        h.site.fail_mode = "timeout_before_create"
        h.decide("approve")
        out = h.decide("cancel")
        self.assertEqual(out["task_status"], "cancelled")
        self.assertEqual(len(h.site.jobs), 0)

    # מוודאת שכשהאתר דוחה את המודעה, הסוכן מודיע למשתמשת וחוזר לאישור כדי שאפשר יהיה לערוך.
    def test_site_rejection_returns_to_approval(self):
        h = Harness()
        h.say(AD_TEXT)
        h.site.fail_mode = "reject"
        out = h.decide("approve")
        self.assertEqual(pending(out)["kind"], "approve_ad")
        self.assertTrue(any("האתר לא קיבל" in t for t in assistant_texts(h.view())))
        self.assertEqual(len(h.site.jobs), 0)


# בדיקות של הניתוב בגרף האב ושל חסימת נושאים זרים.
class RoutingTests(unittest.TestCase):
    # מוודאת שהודעות "לא קשור" נספרות ברצף, ושבהגעה לסף הטקסט החופשי מסומן כחסום.
    def test_off_topic_is_counted_in_a_row_and_blocks_text_at_the_limit(self):
        h = Harness(max_offtopic_streak=3)
        for expected in (1, 2, 3):
            out = h.say("מה מזג האוויר?")
            self.assertNotIn("__interrupt__", out)
            self.assertEqual(out["offtopic_streak"], expected)
            self.assertEqual(assistant_texts(out)[-1], messages.OFF_TOPIC_REPLY)
        self.assertEqual(out["notice"], "text_blocked")

    # מוודאת שהודעה רלוונטית מאפסת את המונה ואת סימון החסימה.
    def test_relevant_message_resets_the_streak(self):
        h = Harness()
        h.say("מה מזג האוויר?")
        out = h.say(AD_TEXT)
        self.assertEqual(out["offtopic_streak"], 0)
        self.assertEqual(out["notice"], "")

    # מוודאת שהודעה לא ברורה לא נספרת כ"לא קשור" (הגנה מפני טעויות סיווג).
    def test_unclear_message_is_not_counted(self):
        h = Harness()
        out = h.say("הממ")
        self.assertEqual(assistant_texts(out)[-1], messages.UNCLEAR_INTENT)
        self.assertEqual(out.get("offtopic_streak", 0), 0)

    # מוודאת שבקשה לבחור גרפיקאית נכנסת לזרימה 2 (כאן: אין מודעות פתוחות, ולכן הודעה וסיום).
    def test_choose_designer_goes_to_flow_two(self):
        h = Harness()
        out = h.say("תעזרי לי לבחור גרפיקאית")
        self.assertEqual(assistant_texts(out)[-1], messages.NO_OPEN_JOBS)
        self.assertEqual(out["flow"], "choose_designer")


# בדיקות של בידוד בין שיחות ושל סודות שלא נשמרים.
class IsolationAndSecretsTests(unittest.TestCase):
    # מוודאת שהקוקי לא נשמר בשום מקום ב-checkpoints.
    def test_cookie_is_never_saved_in_checkpoints(self):
        h = Harness()
        h.say(AD_TEXT)
        h.decide("approve")
        stored = " ".join(repr(value) for value in h.saver.storage.values())
        self.assertNotIn("SECRET_SESSION_VALUE_987", stored)
        self.assertNotIn("mock_user=", stored)

    # מוודאת שהודעות לא מוכפלות אחרי שתת-גרף מסיים (באג שנמצא בהרצת הדמו).
    def test_messages_are_not_duplicated_when_a_flow_finishes(self):
        h = Harness()
        h.say(AD_TEXT)
        out = h.decide("approve")
        texts = [m["text"] for m in out["messages"]]
        self.assertEqual(len(texts), len(set(texts)), "no message may appear twice")
        self.assertEqual(sum(1 for t in texts if t.startswith(messages.DRAFT_INTRO)), 1)
        self.assertEqual(len({m["id"] for m in out["messages"]}), len(out["messages"]))

    # מוודאת ששתי שיחות (threads) במקביל לא מתערבבות זו בזו.
    def test_threads_do_not_mix(self):
        h = Harness()
        h.say(AD_TEXT, thread="a")
        out_b = h.say("אני צריכה עיצוב לחנות פרחים", thread="b")
        self.assertEqual(pending(out_b)["kind"], "ask_missing")
        out_a = h.decide("approve", thread="a")
        self.assertEqual(out_a["task_status"], "done")
        self.assertEqual(len(h.site.jobs), 1)
        out_b = h.decide("answer", {"text": "לוגו"}, thread="b")
        self.assertEqual(pending(out_b)["kind"], "approve_ad")


if __name__ == "__main__":
    unittest.main()
