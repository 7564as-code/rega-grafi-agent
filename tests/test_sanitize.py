"""בדיקות להסתרת פרטי קשר (app/sanitize.py).

בודקות שטלפונים ומיילים מוסתרים, ושתקציבים, תאריכים ומספרים רגילים נשארים כמו שהם.
"""
import unittest

from app.sanitize import EMAIL_MASK, PHONE_MASK, sanitize_text


class SanitizeTests(unittest.TestCase):
    # מוודאת שמספרי טלפון ישראליים בפורמטים שונים (נייד, קווי, בינלאומי) מוסתרים.
    def test_masks_israeli_phone_formats(self):
        for number in (
            "0521234567", "052-1234567", "052 123 4567", "03-1234567",
            "+972-52-123-4567", "972521234567", "077-1234567",
        ):
            with self.subTest(number=number):
                self.assertEqual(sanitize_text(f"תתקשרי {number} בבקשה"), f"תתקשרי {PHONE_MASK} בבקשה")

    # מוודאת שכתובת מייל מוסתרת.
    def test_masks_email(self):
        self.assertEqual(sanitize_text("כתבי ל dana.k+x@example.co.il תודה"), f"כתבי ל {EMAIL_MASK} תודה")

    # מוודאת שתקציב, תאריכים ומספרים רגילים לא מוסתרים בטעות כטלפון.
    def test_keeps_budget_dates_and_plain_numbers(self):
        for text in (
            'לוגו עד 800 ש"ח', "עד 2026-12-01", "תקציב 15000", "ב-05.12.2026", "יש לי 3 עסקים",
        ):
            with self.subTest(text=text):
                self.assertEqual(sanitize_text(text), text)


if __name__ == "__main__":
    unittest.main()
