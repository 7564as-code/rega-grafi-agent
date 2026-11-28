"""הדגמה אינטראקטיבית של הסוכן בטרמינל, עם אתר מזויף (שום דבר לא מתפרסם באמת).

מריצים אותה את בטרמינל של עצמך, כי היא קוראת את המפתח מ-agent/.env.
המודל הוא Gemini האמיתי (או fake עם --fake, בלי מפתח ובלי רשת).

  .\\.venv\\Scripts\\python.exe demo_cli.py
  .\\.venv\\Scripts\\python.exe demo_cli.py --fake

דוגמאות למה לכתוב:
  פרסום מודעה:  אני צריכה לוגו לחנות פרחים, עד 800 ש"ח, עד סוף החודש
  בחירת גרפיקאית:  תעזרי לי לבחור גרפיקאית מההצעות
(לאתר המזויף נוספו מראש מודעה פתוחה אחת ושלוש הצעות, כדי שזרימה 2 תעבוד.)
כל "משימה" היא שיחה (thread) נפרדת: אחרי שהיא נגמרת, השיחה הבאה מתחילה מחדש.
יציאה: Ctrl+C.
"""
import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from langgraph.types import Command  # noqa: E402

from app.config import load_settings  # noqa: E402
from app.context import request_cookie  # noqa: E402
from app.deps import Deps  # noqa: E402
from app.gemini_llm import GeminiLLM, LlmUnavailable  # noqa: E402
from app.graphs.parent import build_graph  # noqa: E402
from app.graphs.view import read_thread  # noqa: E402
from app.llm import FakeLLM  # noqa: E402
from app.sanitize import sanitize_text  # noqa: E402
from app.site_api.mock import MockSiteApi  # noqa: E402
from app.tracing import configure_tracing  # noqa: E402

USER_ID = "user-1"


# קוראת את agent/.env (שורות מהצורה NAME=value) לתוך משתני הסביבה של התהליך הזה בלבד.
def load_env_file() -> None:
    path = Path(__file__).parent / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        os.environ.setdefault(name.strip(), value.strip().strip('"').strip("'"))


# מכינה באתר המזויף מודעה פתוחה אחת של המשתמשת ושלוש הצעות, כדי שאפשר יהיה לנסות את זרימה 2.
def seed_site(site: MockSiteApi) -> None:
    job = site.seed_job(USER_ID, title="לוגו לחנות פרחים", category="logo", budget=800,
                        description="לוגו לחנות פרחים קטנה בתל אביב")
    site.seed_proposal(job["id"], "דנה", price=700, delivery_hours=48, categories=["logo"],
                       message="אשמח לעצב לך לוגו עדין. תיק עבודות באתר שלי.", bio="מעצבת לוגואים 6 שנים",
                       portfolio_url="https://example.com/dana")
    site.seed_proposal(job["id"], "רוני", price=1200, delivery_hours=24, categories=["flyer", "banner"],
                       message="מעצב פליירים ובאנרים, יכול גם לוגו.")
    site.seed_proposal(job["id"], "נועה", message="אפשר לדבר בטלפון 052-1234567")


# מדפיסה את הודעות הסוכן החדשות (שעוד לא הוצגו), ומחזירה כמה הודעות יש עכשיו בסך הכול.
def print_new_messages(view, already_printed: int) -> int:
    messages = view.values.get("messages", [])
    for message in messages[already_printed:]:
        if message["role"] == "assistant":
            print(f"\nסוכן: {message['text']}")
    return len(messages)


# קוראת מספר מהמשתמשת בטווח, או טקסט חופשי אם היא כתבה משהו אחר. מחזירה (מספר או None, טקסט).
def read_choice(prompt: str, options: int):
    raw = input(prompt).strip()
    return (int(raw), raw) if raw.isdigit() and 1 <= int(raw) <= options else (None, raw)


# מציגה את השאלה הממתינה כאפשרויות ממוספרות (כמו כפתורים), וקוראת החלטה. טקסט חופשי עובר פירוש של המודל.
def ask_decision(pending: dict, llm) -> dict:
    kind, data = pending["kind"], pending["data"]
    resume: dict | None = None

    while resume is None:
        if kind == "approve_ad":
            print("\n[כפתורים] 1) אישור ופרסום  2) ניסוח מחדש  3) עריכה ידנית  4) ביטול   (או כתבי מה לשנות)")
            number, text = read_choice("את: ", 4)
            if number == 1:
                resume = {"action": "approve", "payload": {}}
            elif number == 2:
                resume = {"action": "rewrite", "payload": {"note": input("מה לשנות? ").strip()}}
            elif number == 3:
                field = input("איזה שדה? (title/description/budget): ").strip()
                value = input("ערך חדש: ").strip()
                if field == "budget":
                    value = float(value)
                resume = {"action": "edit", "payload": {"fields": {field: value}}}
            elif number == 4:
                resume = {"action": "cancel", "payload": {}}
            else:
                resume = interpret_text(llm, kind, text)
        elif kind == "select_designer":
            proposals = data["proposals"]
            print("\n[כפתורים] בחרי מספר גרפיקאית (0 = ביטול):")
            for index, proposal in enumerate(proposals, start=1):
                star = "  <- מומלצת" if proposal["id"] == data["best_id"] else ""
                print(f"  {index}) {proposal['display_name']}{star}")
            number, _ = read_choice("את: ", len(proposals))
            raw_cancel = number is None
            if number is not None:
                resume = {"action": "select", "payload": {"proposal_id": proposals[number - 1]["id"]}}
            elif raw_cancel:
                resume = {"action": "cancel", "payload": {}}
        elif kind == "choose_job":
            jobs = data["jobs"]
            number, _ = read_choice("[כפתורים] בחרי מספר מודעה (0 = ביטול): ", len(jobs))
            resume = (
                {"action": "choose_job", "payload": {"job_id": jobs[number - 1]["id"]}}
                if number else {"action": "cancel", "payload": {}}
            )
        elif kind == "reject_others":
            print(f"\n[כפתורים] 1) כן, לדחות את {data['count']} ההצעות האחרות  2) להשאיר אותן")
            number, _ = read_choice("את: ", 2)
            if number in (1, 2):
                resume = {"action": "reject_others" if number == 1 else "keep_others", "payload": {}}
        elif kind in ("retry_publish", "retry_accept"):
            print("\n[כפתורים] 1) לנסות שוב  2) ביטול")
            number, _ = read_choice("את: ", 2)
            if number in (1, 2):
                resume = {"action": "retry" if number == 1 else "cancel", "payload": {}}
        else:  # ask_missing: טקסט חופשי הוא המענה
            text = input("\nאת (כתבי את המידע החסר, או 'ביטול'): ").strip()
            resume = interpret_text(llm, kind, sanitize_text(text))
    return resume


# מפרשת טקסט חופשי לפי המודל. פעולות "off_topic" ו-"unclear" לא ממשיכות את הגרף, ושואלים שוב.
def interpret_text(llm, kind: str, text: str) -> dict | None:
    result = llm.interpret_response(kind, text, {})
    if result["action"] in ("off_topic", "unclear"):
        print("סוכן: לא הבנתי, אפשר ללחוץ על אחד הכפתורים או לנסח מחדש.")
        return None
    return result


# הלולאה הראשית: מציגה הודעות, שואלת החלטה אם יש שאלה ממתינה, ואחרת קוראת הודעה חדשה.
def main() -> None:
    load_env_file()
    configure_tracing()
    settings = load_settings()
    use_fake = "--fake" in sys.argv or settings.use_fake_llm
    if not use_fake and not os.environ.get("GOOGLE_API_KEY"):
        print("GOOGLE_API_KEY לא נמצא ב-agent\\.env. אפשר להריץ עם --fake בלי מפתח.")
        return

    llm = FakeLLM() if use_fake else GeminiLLM(settings.llm_model, max_retries=settings.llm_max_retries)
    site = MockSiteApi()
    seed_site(site)
    graph = build_graph(Deps(llm=llm, site_api=site, settings=settings), InMemorySaver())
    request_cookie.set(f"mock_user={USER_ID}")

    print(f"מצב: {'fake LLM' if use_fake else 'Gemini ' + settings.llm_model} | אתר מזויף | יציאה: Ctrl+C")
    thread, printed = str(uuid.uuid4()), 0
    while True:
        config = {"configurable": {"thread_id": thread}}
        view = read_thread(graph, config)
        printed = print_new_messages(view, printed)

        if view.pending:
            resume = ask_decision(view.pending, llm)
            payload = Command(resume=resume)
        else:
            if view.values.get("task_status") in ("done", "cancelled"):
                print("\n--- המשימה הסתיימה. שיחה חדשה ---")
                thread, printed = str(uuid.uuid4()), 0
                config = {"configurable": {"thread_id": thread}}
            text = input("\nאת: ").strip()
            if not text:
                continue
            payload = {"user_id": USER_ID, "messages": [{"role": "user", "text": sanitize_text(text)}]}

        try:
            graph.invoke(payload, config)
        except LlmUnavailable:
            print("סוכן: המודל לא זמין כרגע. אפשר לנסות שוב בעוד רגע.")
        except KeyboardInterrupt:
            raise
        except Exception as error:
            print(f"שגיאה: {type(error).__name__}: {str(error)[:200]}")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nלהתראות.")
