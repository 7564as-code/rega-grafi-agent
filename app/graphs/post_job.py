"""זרימה 1: פרסום מודעה.

הסדר: חילוץ שדות ← (שאלה על שדות חסרים) ← ניסוח ← [interrupt: אישור] ← פרסום.

הכללים שהגרף הזה שומר:
- שום דבר לא נשלח לאתר לפני החלטה מפורשת "approve".
- עבודת המודל נעשית בצעדים שאין בהם interrupt, כי צעד שיש בו interrupt
  רץ מחדש מההתחלה כשהגרף ממשיך.
- הפרסום מוגן מפני כפילויות (ראו הצעד publish).
"""
from datetime import timedelta

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app import messages
from app.deps import Deps
from app.graphs.state import State
from app.site_api.base import SiteApiAmbiguous, SiteApiError
from app.validation import missing_fields, parse_deadline, validate_ad

# השדות שמותר לערוך ידנית.
EDITABLE_FIELDS = ("title", "description", "category", "budget", "deadline")


# יוצרת הודעה של הסוכן בפורמט שנשמר ברשימת ההודעות.
def _say(text: str) -> dict:
    return {"role": "assistant", "text": text}


# מחזירה את הטקסט האחרון שהמשתמשת כתבה (או טקסט ריק אם אין).
def _last_user_text(state: State) -> str:
    for message in reversed(state.get("messages", [])):
        if message["role"] == "user":
            return message["text"]
    return ""


# בונה ומחזירה את תת-הגרף של פרסום מודעה. התלויות (מודל, אתר, הגדרות) מגיעות מבחוץ.
def build_post_job(deps: Deps):
    llm, site, settings = deps.llm, deps.site_api, deps.settings

    # ---- חילוץ שדות ----------------------------------------------------

    # מחלץ מהטקסט את שדות המודעה, ממזג אותם עם מה שכבר ידוע, ובודק אילו שדות חובה חסרים.
    def extract(state: State) -> dict:
        current = state.get("extracted", {})
        found = llm.extract_fields(_last_user_text(state), current, state.get("missing", []))
        merged = {**current, **{k: v for k, v in found.items() if v not in (None, "")}}
        return {
            "extracted": merged,
            "missing": missing_fields(merged),
            "flow": "post_job",
            "task_status": "active",
        }

    # מחליט לאן ממשיכים אחרי החילוץ: לשאול על שדה חסר, או לנסח.
    def after_extract(state: State) -> str:
        return "ask_prompt" if state["missing"] else "draft"

    # מוסיף הודעה שמבקשת את השדות החסרים. נפרד מהצעד שממתין, כדי שההודעה תישמר בהיסטוריה.
    def ask_prompt(state: State) -> dict:
        labels = [messages.FIELD_LABELS[name] for name in state["missing"]]
        return {"messages": [_say(messages.ask_missing(labels))]}

    # עוצר וממתין לתשובה של המשתמשת על השדות החסרים (interrupt). תשובה מתווספת כהודעה שלה.
    def ask_wait(state: State) -> dict:
        resume = interrupt(
            {
                "kind": "ask_missing",
                "data": {"missing": state["missing"]},
                "allowed_actions": ["answer", "cancel"],
            }
        )
        action = resume.get("action")
        if action == "answer":
            text = resume.get("payload", {}).get("text", "")
            return {"decision": {"action": "answer"}, "messages": [{"role": "user", "text": text}]}
        if action == "cancel":
            return {"decision": {"action": "cancel"}}
        return {"decision": {"action": "unclear"}}

    # מחליט לאן ממשיכים אחרי התשובה: ביטול, חילוץ מחדש, או שאלה חוזרת אם לא הובן.
    def after_ask(state: State) -> str:
        action = state["decision"]["action"]
        if action == "cancel":
            return "cancel"
        if action == "answer":
            return "extract"
        return "ask_prompt"

    # ---- ניסוח ---------------------------------------------------------

    # מנסח את המודעה (או מנסח מחדש לפי הערה), ומוסיף אותה כהודעה. סופר ניסוחים מחדש.
    def draft(state: State) -> dict:
        decision = state.get("decision") or {}
        used = state.get("revision_count", 0)
        replies, intro = [], messages.DRAFT_INTRO
        if decision.get("action") == "rewrite":
            note = decision.get("payload", {}).get("note")
            used += 1
            old = state["draft"]
            new_draft = llm.draft_ad(old, note)
            changed = [f for f in ("budget", "deadline", "category") if new_draft.get(f) != old.get(f)]
            if changed:
                errors = validate_ad(new_draft, deps.now())
                if errors:  # ערך לא תקין (למשל מועד שעבר): משאירים את כל הטיוטה הקודמת ומסבירים.
                    new_draft = old
                    replies.append(_say(messages.edit_invalid(errors)))
                else:  # אומרים במפורש מה השתנה, כדי שלא ישתנה שדה בלי שרואים.
                    intro = messages.changed_fields(old, new_draft, changed) + "\n" + intro
        else:
            # הטיוטה הראשונה: החילוץ כבר מנסח כותרת ותיאור בעברית, ולכן אין קריאה נוספת למודל (חוסך מכסה).
            new_draft = dict(state["extracted"])
        replies.append(_say(messages.format_draft(new_draft, intro)))
        return {
            "draft": new_draft,
            "revision_count": used,
            "decision": {},
            "messages": replies,
        }

    # ---- אישור (interrupt ראשון) ----------------------------------------

    # עוצר וממתין להחלטת המשתמשת על הטיוטה. אם נגמרו הניסוחים מחדש, הפעולה "rewrite" לא מוצעת.
    def approval(state: State) -> dict:
        left = settings.max_revisions_per_thread - state.get("revision_count", 0)
        allowed = ["approve", "edit", "cancel"] + (["rewrite"] if left > 0 else [])
        resume = interrupt(
            {
                "kind": "approve_ad",
                "data": {"draft": state["draft"], "revisions_left": max(left, 0)},
                "allowed_actions": allowed,
            }
        )
        return {"decision": {"action": resume.get("action"), "payload": resume.get("payload", {})}}

    # מחליט לאן ממשיכים לפי ההחלטה: פרסום, עריכה, ניסוח מחדש, ביטול, או הודעת שגיאה.
    def after_approval(state: State) -> str:
        action = state["decision"]["action"]
        left = settings.max_revisions_per_thread - state.get("revision_count", 0)
        if action == "approve":
            return "mark_attempt"
        if action == "edit":
            return "apply_edit"
        if action == "rewrite":
            return "draft" if left > 0 else "limit_notice"
        if action == "cancel":
            return "cancel"
        return "unclear_notice"

    # מודיע שנגמרו הניסוחים מחדש, בלי לקרוא למודל. חוזר לאישור.
    def limit_notice(state: State) -> dict:
        return {"messages": [_say(messages.REWRITE_LIMIT)]}

    # מודיע שלא הובנה ההחלטה (פעולה לא מוכרת). חוזר לאישור, בלי לפרסם.
    def unclear_notice(state: State) -> dict:
        return {"messages": [_say(messages.UNCLEAR_ANSWER)]}

    # מחיל עריכה ידנית על הטיוטה אחרי בדיקת תקינות. עריכה אינה אישור: חוזרים לבקש אישור.
    def apply_edit(state: State) -> dict:
        changes = state["decision"].get("payload", {}).get("fields", {})
        candidate = {**state["draft"], **{k: v for k, v in changes.items() if k in EDITABLE_FIELDS}}
        errors = validate_ad(candidate, deps.now())
        if errors:
            return {"messages": [_say(messages.edit_invalid(errors))]}
        return {"draft": candidate, "messages": [_say(messages.format_draft(candidate, messages.EDIT_DONE))]}

    # ---- פרסום ---------------------------------------------------------

    # רושם את זמן תחילת הניסיון לפני הקריאה לאתר. כך ניסיון חוזר יוכל לחפש מודעה שנוצרה אחרי הרגע הזה.
    def mark_attempt(state: State) -> dict:
        return {"publish_attempt_started_at": deps.now().isoformat(), "publish_error": ""}

    # מחפש אצל המשתמשת מודעה זהה לטיוטה שנוצרה אחרי תחילת הניסיון (בטווח של 5 שניות לאחור).
    def _find_duplicate(state: State):
        started = parse_deadline(state["publish_attempt_started_at"])
        wanted = state["draft"]
        for job in site.list_jobs_for_owner(state["user_id"]):
            created = parse_deadline(job["created_at"])
            if (
                job["title"] == wanted["title"]
                and job["description"] == wanted["description"]
                and job["category"] == wanted["category"]
                and created is not None
                and created >= started - timedelta(seconds=5)
            ):
                return job
        return None

    # שולח את המודעה לאתר. קודם בודק כפילות (כדי שהרצה חוזרת של הצעד לא תפרסם פעמיים).
    # כשל לא ברור: בודק שוב אם נוצרה מודעה. כשל ברור של האתר: מדווח למה נדחתה.
    def publish(state: State) -> dict:
        try:
            job = _find_duplicate(state)
            if job is None:
                job = site.create_job(state["draft"])
        except SiteApiAmbiguous:
            try:
                job = _find_duplicate(state)
            except (SiteApiAmbiguous, SiteApiError):
                job = None
            if job is None:
                return {"publish_error": "uncertain"}
        except SiteApiError as error:
            return {"publish_error": f"rejected:{error.message}"}
        return {"published_job": job, "publish_error": ""}

    # מחליט לאן ממשיכים אחרי הפרסום: הצלחה, דחייה ברורה, או כשל לא ברור (ניסיון חוזר באישור).
    def after_publish(state: State) -> str:
        error = state.get("publish_error", "")
        if not error:
            return "publish_done"
        return "retry_prompt" if error == "uncertain" else "publish_rejected"

    # מדווח שהמודעה פורסמה, עם קישור, ומסמן שהמשימה הסתיימה.
    def publish_done(state: State) -> dict:
        url = deps.job_url(state["published_job"]["id"])
        return {"task_status": "done", "messages": [_say(messages.published(url))]}

    # מדווח שהאתר דחה את המודעה ולמה, ומחזיר לאישור כדי שאפשר יהיה לערוך.
    def publish_rejected(state: State) -> dict:
        reason = state["publish_error"].split(":", 1)[1]
        return {"decision": {}, "messages": [_say(messages.publish_rejected(reason))]}

    # ---- ניסיון חוזר אחרי כשל לא ברור (interrupt שני) --------------------

    # מוסיף הודעה ששואלת אם לנסות לפרסם שוב. נפרד מהצעד שממתין, כדי שההודעה תישמר בהיסטוריה.
    def retry_prompt(state: State) -> dict:
        return {"messages": [_say(messages.PUBLISH_UNCERTAIN)]}

    # עוצר וממתין להחלטה אם לנסות שוב או לבטל. ניסיון חוזר אף פעם לא קורה אוטומטית.
    def retry_wait(state: State) -> dict:
        resume = interrupt(
            {"kind": "retry_publish", "data": {}, "allowed_actions": ["retry", "cancel"]}
        )
        return {"decision": {"action": resume.get("action"), "payload": {}}}

    # מחליט לאן ממשיכים: ניסיון חוזר (בלי לאפס את זמן תחילת הניסיון), ביטול, או שאלה חוזרת.
    def after_retry(state: State) -> str:
        action = state["decision"]["action"]
        if action == "retry":
            return "publish"
        if action == "cancel":
            return "cancel"
        return "retry_prompt"

    # ---- סיום ----------------------------------------------------------

    # מסמן שהמשימה בוטלה ומודיע שלא פורסם דבר.
    def cancel(state: State) -> dict:
        return {"task_status": "cancelled", "messages": [_say(messages.CANCELLED)]}

    # ---- בניית הגרף ------------------------------------------------------
    graph = StateGraph(State)
    for name, node in [
        ("extract", extract), ("ask_prompt", ask_prompt), ("ask_wait", ask_wait),
        ("draft", draft), ("approval", approval), ("limit_notice", limit_notice),
        ("unclear_notice", unclear_notice), ("apply_edit", apply_edit),
        ("mark_attempt", mark_attempt), ("publish", publish),
        ("publish_done", publish_done), ("publish_rejected", publish_rejected),
        ("retry_prompt", retry_prompt), ("retry_wait", retry_wait), ("cancel", cancel),
    ]:
        graph.add_node(name, node)

    graph.add_edge(START, "extract")
    graph.add_conditional_edges("extract", after_extract, ["ask_prompt", "draft"])
    graph.add_edge("ask_prompt", "ask_wait")
    graph.add_conditional_edges("ask_wait", after_ask, ["cancel", "extract", "ask_prompt"])
    graph.add_edge("draft", "approval")
    graph.add_conditional_edges(
        "approval", after_approval,
        ["mark_attempt", "apply_edit", "draft", "limit_notice", "cancel", "unclear_notice"],
    )
    for name in ("limit_notice", "unclear_notice", "apply_edit", "publish_rejected"):
        graph.add_edge(name, "approval")
    graph.add_edge("mark_attempt", "publish")
    graph.add_conditional_edges(
        "publish", after_publish, ["publish_done", "publish_rejected", "retry_prompt"]
    )
    graph.add_edge("retry_prompt", "retry_wait")
    graph.add_conditional_edges("retry_wait", after_retry, ["publish", "cancel", "retry_prompt"])
    graph.add_edge("publish_done", END)
    graph.add_edge("cancel", END)
    return graph.compile()
