"""בדיקות ללוגיקה של GeminiLLM, בלי רשת ובלי מפתח.

מזריקים "צ'אט" מזויף שמחזיר תשובות מוכנות מראש. הבדיקות בודקות את הקוד שלנו
(ניסיונות חוזרים, מוני הצלחה וכשל, שמירת שדות, הגבלת פעולות), ולא את איכות המודל.
"""
import unittest
from datetime import datetime, timezone

from app.gemini_llm import GeminiLLM, LlmUnavailable, _Draft, _Extracted, _Intent, _Response

NOW = datetime(2026, 11, 23, 10, 0, tzinfo=timezone.utc)


# "צ'אט" מזויף: מחזיר בכל קריאה את הפריט הבא מהרשימה (או זורק אותו אם זו שגיאה).
class FakeChat:
    # שומרת את רשימת התשובות שיוחזרו לפי הסדר.
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    # מחזירה אובייקט שמתנהג כמו chat.with_structured_output(schema).
    def with_structured_output(self, schema):
        return self

    # מחזירה את התשובה הבאה, או זורקת אותה אם היא שגיאה.
    def invoke(self, messages):
        self.calls += 1
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


# בונה GeminiLLM עם צ'אט מזויף, בלי המתנה בין ניסיונות.
def make(responses, max_retries=2):
    chat = FakeChat(responses)
    llm = GeminiLLM("test-model", now=lambda: NOW, max_retries=max_retries, chat=chat, sleep=lambda s: None)
    return llm, chat


class GeminiLlmTests(unittest.TestCase):
    # מוודאת שכשל חד-פעמי מנוסה שוב, ושהמונים נכונים (הצלחה אחת, כשל אחד).
    def test_retries_after_a_failure_and_counts_both(self):
        llm, chat = make([RuntimeError("boom"), _Intent(intent="post_job")])
        self.assertEqual(llm.classify_intent("אני צריכה לוגו"), "post_job")
        self.assertEqual((llm.successes, llm.failures), (1, 1))

    # מוודאת שאחרי כל הניסיונות נזרקת LlmUnavailable, ושאף קריאה לא נספרת כהצלחה.
    def test_raises_unavailable_when_all_attempts_fail(self):
        llm, chat = make([RuntimeError("1"), RuntimeError("2"), RuntimeError("3")], max_retries=2)
        with self.assertRaises(LlmUnavailable):
            llm.classify_intent("שלום")
        self.assertEqual((llm.successes, llm.failures), (0, 3))

    # מוודאת שחילוץ ממיר תאריך לפורמט של האתר, ולא דורס כותרת ותיאור שכבר ידועים.
    def test_extract_converts_deadline_and_keeps_known_title(self):
        extracted = _Extracted(
            title="כותרת חדשה", description="תיאור חדש", category="logo", budget=800.0, deadline="2026-11-30"
        )
        llm, _ = make([extracted])
        found = llm.extract_fields("טקסט", {"title": "ישן", "description": "ישן"}, ["category"])
        self.assertEqual(found, {"category": "logo", "budget": 800, "deadline": "2026-11-30T12:00:00+00:00"})

    # מוודאת שתאריך בפורמט לא תקין נזרק ולא נשלח לאתר.
    def test_extract_drops_invalid_deadline(self):
        llm, _ = make([_Extracted(title="לוגו", description="לוגו", deadline="בקרוב")])
        self.assertNotIn("deadline", llm.extract_fields("לוגו", {}, []))

    # מוודאת שניסוח משנה רק כותרת ותיאור, ושקטגוריה, תקציב ומועד נשארים מהקוד.
    def test_draft_changes_only_title_and_description(self):
        base = {"title": "א", "description": "ב", "category": "logo", "budget": 800, "deadline": "2026-11-30T12:00:00+00:00"}
        llm, _ = make([_Draft(title="לוגו לחנות פרחים", description="תיאור מלוטש")])
        out = llm.draft_ad(base, None)
        self.assertEqual(out["title"], "לוגו לחנות פרחים")
        self.assertEqual(out["description"], "תיאור מלוטש")
        self.assertEqual((out["category"], out["budget"], out["deadline"]), ("logo", 800, base["deadline"]))

    # מוודאת ששינויי תקציב ומועד מוחלים רק כשיש הערת תיקון, ולעולם לא בלעדיה.
    def test_field_changes_apply_only_with_a_note(self):
        base = {"title": "כותרת טובה", "description": "ב", "category": "logo", "budget": 800}
        change = _Draft(title="כותרת טובה", description="ב", new_budget=900.0, new_deadline="2027-01-01")
        llm, _ = make([change, change])
        without_note = llm.draft_ad(base, None)
        self.assertEqual((without_note["budget"], without_note.get("deadline")), (800, None))
        with_note = llm.draft_ad(base, "תקציב 900 עד ינואר")
        self.assertEqual((with_note["budget"], with_note["deadline"]), (900, "2027-01-01T12:00:00+00:00"))

    # מוודאת שכותרת קצרה מדי מהמודל לא מחליפה את הכותרת הקיימת.
    def test_draft_keeps_old_title_if_model_title_too_short(self):
        base = {"title": "כותרת טובה", "description": "ב", "category": "logo"}
        llm, _ = make([_Draft(title="א", description="תיאור")])
        self.assertEqual(llm.draft_ad(base, None)["title"], "כותרת טובה")

    # מוודאת שניסוח מחדש מעביר את הערת המשתמשת בתוחמות.
    def test_rewrite_note_is_returned_in_payload(self):
        llm, _ = make([_Response(action="rewrite", note="יותר חם")])
        result = llm.interpret_response("approve_ad", "תעשי יותר חם", {})
        self.assertEqual(result, {"action": "rewrite", "payload": {"note": "יותר חם"}})

    # מוודאת שאישור פרסום בטקסט חופשי אינו אפשרי (approve לא ברשימה), וכל פעולה אסורה הופכת ל-unclear.
    def test_typed_approval_is_not_possible(self):
        llm, _ = make([_Response(action="answer")])
        self.assertEqual(llm.interpret_response("approve_ad", "פרסמי", {})["action"], "unclear")
        self.assertNotIn("approve", __import__("app.gemini_llm", fromlist=["x"]).ALLOWED_ACTIONS["approve_ad"])

    # מוודאת שמענה לשאלה על שדה חסר מחזיר את הטקסט המקורי של המשתמשת.
    def test_answer_returns_original_text(self):
        llm, _ = make([_Response(action="answer")])
        result = llm.interpret_response("ask_missing", "לוגו", {})
        self.assertEqual(result, {"action": "answer", "payload": {"text": "לוגו"}})


if __name__ == "__main__":
    unittest.main()
