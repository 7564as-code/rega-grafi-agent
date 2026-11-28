"""זרימה 2: בחירת גרפיקאית מתוך ההצעות שהתקבלו למודעה.

הסדר: בחירת מודעה ← שליפת הצעות ← ענף לפי מספר ההצעות (אין / אחת / כמה) ← השוואה לדרישות
← [interrupt: בחירת גרפיקאית] ← אישור ההצעה ← [interrupt: לדחות את השאר?] ← דחייה.

הכללים שהגרף הזה שומר:
- אישור הצעה נשלח לאתר רק אחרי בחירה מפורשת בכפתור, ודחיית השאר רק אחרי אישור נפרד.
- לפני האישור שולפים את ההצעות מחדש, כדי לא לפעול על נתונים מיושנים.
- טקסט שגרפיקאיות כתבו (הודעה, תיאור) עובר הסתרת פרטי קשר, ונחשב נתונים לא מהימנים.
- דחייה אינה הפיכה, ולכן השאלה עליה מנוסחת כך, וכשל חלקי לא מנוסה שוב אוטומטית.
"""
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app import messages
from app.deps import Deps
from app.graphs.state import State
from app.sanitize import sanitize_text
from app.site_api.base import SiteApiAmbiguous, SiteApiError


# יוצרת הודעה של הסוכן בפורמט שנשמר ברשימת ההודעות.
def _say(text: str) -> dict:
    return {"role": "assistant", "text": text}


# מקצרת הצעה מהאתר למה שהסוכן צריך, ומסתירה פרטי קשר בטקסטים שהגרפיקאית כתבה.
def _compact_proposal(proposal: dict) -> dict:
    designer = proposal.get("designer") or {}
    return {
        "id": proposal["id"],
        "designer_id": proposal.get("designer_id"),
        "display_name": sanitize_text(designer.get("display_name") or "") or None,
        "price": proposal.get("price"),
        "delivery_hours": proposal.get("delivery_hours"),
        "message": sanitize_text(proposal.get("message") or "")[:500],
        "bio": sanitize_text(designer.get("bio") or "")[:300] or None,
        "categories": designer.get("categories") or [],
        "portfolio_url": designer.get("portfolio_url"),
        "status": proposal.get("status"),
    }


# מקצרת מודעה למה שהסוכן צריך להשוואה.
def _compact_job(job: dict) -> dict:
    return {k: job.get(k) for k in ("id", "title", "description", "category", "budget", "deadline")}


# מתקנת את תוצאת ההשוואה של המודל: מזהה "מומלצת" שלא קיים מוחלף בראשונה, מזהים לא קיימים או
# כפולים בדירוג נזרקים, והצעות שחסרות בדירוג מתווספות בסוף עם "לא צוין". כך הדירוג תמיד שלם ותקין.
def normalize_analysis(raw: dict, ids: list[str]) -> dict:
    best_id = raw.get("best_id")
    best_reason, best_cons = raw.get("best_reason"), raw.get("best_cons")
    if best_id not in ids:
        best_id, best_reason, best_cons = ids[0], messages.NOT_SPECIFIED, messages.NOT_SPECIFIED

    seen, ranking = {best_id}, []
    for item in raw.get("ranking", []):
        if item.get("id") in ids and item["id"] not in seen:
            ranking.append({"id": item["id"], "reason": item.get("reason") or messages.NOT_SPECIFIED})
            seen.add(item["id"])
    for pid in ids:
        if pid not in seen:
            ranking.append({"id": pid, "reason": messages.NOT_SPECIFIED})
    return {"best_id": best_id, "best_reason": best_reason, "best_cons": best_cons, "ranking": ranking}


# בונה ומחזירה את תת-הגרף של בחירת גרפיקאית. התלויות (מודל, אתר, הגדרות) מגיעות מבחוץ.
def build_choose_designer(deps: Deps):
    llm, site = deps.llm, deps.site_api

    # ---- בחירת מודעה ---------------------------------------------------

    # שולף את המודעות הפתוחות של המשתמשת (רק שלה).
    def fetch_jobs(state: State) -> dict:
        jobs = [_compact_job(j) for j in site.list_open_jobs_for_owner(state["user_id"])]
        return {"flow": "choose_designer", "task_status": "active", "open_jobs": jobs, "decision": {}}

    # מחליט לפי מספר המודעות: אין, אחת (נבחרת לבד), או כמה (שואלים באיזו).
    def after_jobs(state: State) -> str:
        count = len(state["open_jobs"])
        return "no_jobs" if count == 0 else "single_job" if count == 1 else "job_prompt"

    # מדווח שאין מודעות פתוחות ומסיים.
    def no_jobs(state: State) -> dict:
        return {"task_status": "done", "messages": [_say(messages.NO_OPEN_JOBS)]}

    # יש מודעה אחת: בוחר אותה אוטומטית ומודיע על כך.
    def single_job(state: State) -> dict:
        job = state["open_jobs"][0]
        return {"job_id": job["id"], "job": job, "messages": [_say(messages.single_job_selected(job["title"]))]}

    # מוסיף הודעה עם רשימת המודעות לבחירה (נפרד מהצעד שממתין, כדי שההודעה תישמר בהיסטוריה).
    def job_prompt(state: State) -> dict:
        return {"messages": [_say(messages.format_job_list(state["open_jobs"]))]}

    # עוצר וממתין לבחירת מודעה (interrupt).
    def job_wait(state: State) -> dict:
        resume = interrupt(
            {
                "kind": "choose_job",
                "data": {"jobs": [{"id": j["id"], "title": j["title"]} for j in state["open_jobs"]]},
                "allowed_actions": ["choose_job", "cancel"],
            }
        )
        return {"decision": {"action": resume.get("action"), "payload": resume.get("payload", {})}}

    # מחליט אחרי הבחירה: ביטול, מודעה תקפה מהרשימה, או שאלה חוזרת. מזהה שלא ברשימה לא מתקבל.
    def after_job_wait(state: State) -> str:
        decision = state["decision"]
        if decision["action"] == "cancel":
            return "cancel"
        valid = {j["id"] for j in state["open_jobs"]}
        if decision["action"] == "choose_job" and decision["payload"].get("job_id") in valid:
            return "set_job"
        return "job_prompt"

    # קובע את המודעה שנבחרה.
    def set_job(state: State) -> dict:
        job_id = state["decision"]["payload"]["job_id"]
        job = next(j for j in state["open_jobs"] if j["id"] == job_id)
        return {"job_id": job_id, "job": job, "decision": {}}

    # ---- שליפת הצעות ---------------------------------------------------

    # שולף את ההצעות הממתינות של המודעה. כשל בקריאה (פעולה בלי השפעה) מסתיים בהודעה.
    def fetch_proposals(state: State) -> dict:
        try:
            raw = site.list_proposals(state["job_id"])
        except (SiteApiError, SiteApiAmbiguous):
            return {"proposals": [], "accept_result": "fetch_failed"}
        pending = [_compact_proposal(p) for p in raw if p.get("status") == "pending"]
        return {"proposals": pending, "accept_result": ""}

    # הענף לפי מספר ההצעות: כשל בשליפה, אין הצעות, או יש (אחת או כמה) והולכים להשוואה.
    def after_fetch(state: State) -> str:
        if state.get("accept_result") == "fetch_failed":
            return "fetch_failed"
        return "no_proposals" if not state["proposals"] else "analyze"

    # מדווח שלא ניתן היה לקרוא את ההצעות ומסיים (לא בוצעה שום פעולה).
    def fetch_failed(state: State) -> dict:
        return {"task_status": "cancelled", "messages": [_say(messages.FETCH_FAILED)]}

    # מדווח שאין עדיין הצעות למודעה ומסיים.
    def no_proposals(state: State) -> dict:
        return {"task_status": "done", "messages": [_say(messages.no_proposals(state["job"]["title"]))]}

    # ---- השוואה ---------------------------------------------------------

    # משווה את ההצעות לדרישות (מודל), ומתקן את התוצאה: מזהים לא קיימים נזרקים, ומה שחסר בדירוג מתווסף.
    def analyze(state: State) -> dict:
        proposals = state["proposals"]
        analysis = normalize_analysis(
            llm.compare_proposals(state["job"], proposals), [p["id"] for p in proposals]
        )
        by_id = {p["id"]: p for p in proposals}
        return {"analysis": analysis, "messages": [_say(messages.format_analysis(by_id, analysis))]}

    # ---- בחירה (interrupt) ----------------------------------------------

    # עוצר וממתין לבחירת גרפיקאית (interrupt). רק בחירה מפורשת (כפתור) ממשיכה לאישור.
    def select_wait(state: State) -> dict:
        resume = interrupt(
            {
                "kind": "select_designer",
                "data": {
                    "best_id": state["analysis"]["best_id"],
                    "analysis": state["analysis"],
                    "proposals": state["proposals"],
                },
                "allowed_actions": ["select", "cancel"],
            }
        )
        decision = {"action": resume.get("action"), "payload": resume.get("payload", {})}
        update: dict = {"decision": decision}
        if decision["action"] == "select":
            update["chosen_id"] = decision["payload"].get("proposal_id", "")
        return update

    # מחליט אחרי הבחירה: ביטול, בחירה תקפה (אישור), או הודעת שגיאה אם המזהה לא ברשימה.
    def after_select(state: State) -> str:
        if state["decision"]["action"] == "cancel":
            return "cancel"
        valid = {p["id"] for p in state["proposals"]}
        if state["decision"]["action"] == "select" and state.get("chosen_id") in valid:
            return "accept"
        return "select_notice"

    # מודיע שהבחירה לא תקפה וחוזר לבחירה.
    def select_notice(state: State) -> dict:
        return {"messages": [_say(messages.SELECT_INVALID)]}

    # ---- אישור ההצעה -----------------------------------------------------

    # בודק מחדש את מצב ההצעה אחרי תקלה לא ברורה: אושרה, או לא ברור.
    def _verify_accept(job_id: str, proposal_id: str) -> str:
        try:
            for proposal in site.list_proposals(job_id):
                if proposal["id"] == proposal_id:
                    return "accepted" if proposal["status"] == "accepted" else "uncertain"
        except (SiteApiAmbiguous, SiteApiError):
            pass
        return "uncertain"

    # שולח לאתר אישור של ההצעה הנבחרת. קודם שולף מחדש (הצעה שכבר לא ממתינה = לא פועלים).
    # הצעה שכבר אושרה (למשל בניסיון קודם שאבדה תשובתו) נחשבת הצלחה, כדי שניסיון חוזר לא יטעה.
    def accept(state: State) -> dict:
        proposal_id, job_id = state["chosen_id"], state["job_id"]
        try:
            current = site.list_proposals(job_id)
            target = next((p for p in current if p["id"] == proposal_id), None)
            if target is None:
                return {"accept_result": "stale"}
            if target["status"] == "accepted":
                return {"accept_result": "accepted"}
            if target["status"] != "pending":
                return {"accept_result": "stale"}
            site.decide_proposal(proposal_id, "accepted")
        except SiteApiAmbiguous:
            return {"accept_result": _verify_accept(job_id, proposal_id)}
        except SiteApiError as error:
            if error.code == "ALREADY_DECIDED":
                return {"accept_result": "stale"}
            return {"accept_result": f"rejected:{error.message}"}
        return {"accept_result": "accepted"}

    # מחליט אחרי האישור: להציע דחייה של השאר, לסיים, או לטפל בכשל.
    def after_accept(state: State) -> str:
        result = state["accept_result"]
        if result == "accepted":
            others = [p for p in state["proposals"] if p["id"] != state["chosen_id"]]
            return "reject_prompt" if others else "finish"
        if result == "stale":
            return "stale"
        if result == "uncertain":
            return "retry_prompt"
        return "accept_rejected"

    # שם הגרפיקאית שנבחרה (להודעות).
    def _chosen_name(state: State) -> str | None:
        return next((p["display_name"] for p in state["proposals"] if p["id"] == state["chosen_id"]), None)

    # מדווח שההצעה אושרה ומסיים (כשאין הצעות נוספות).
    def finish(state: State) -> dict:
        return {"task_status": "done", "messages": [_say(messages.accepted(_chosen_name(state)))]}

    # מדווח שההצעה כבר לא ממתינה ולכן לא נשלח כלום.
    def stale(state: State) -> dict:
        return {"task_status": "cancelled", "messages": [_say(messages.ACCEPT_STALE)]}

    # מדווח שהאתר דחה את האישור ולמה.
    def accept_rejected(state: State) -> dict:
        reason = state["accept_result"].split(":", 1)[1]
        return {"task_status": "cancelled", "messages": [_say(messages.accept_rejected(reason))]}

    # ---- ניסיון חוזר אחרי כשל לא ברור (interrupt) -------------------------

    # מוסיף הודעה ששואלת אם לנסות לאשר שוב.
    def retry_prompt(state: State) -> dict:
        return {"messages": [_say(messages.ACCEPT_UNCERTAIN)]}

    # עוצר וממתין להחלטה אם לנסות שוב או לבטל. ניסיון חוזר אף פעם לא קורה אוטומטית.
    def retry_wait(state: State) -> dict:
        resume = interrupt({"kind": "retry_accept", "data": {}, "allowed_actions": ["retry", "cancel"]})
        return {"decision": {"action": resume.get("action"), "payload": {}}}

    # מחליט: ניסיון חוזר, ביטול, או שאלה חוזרת.
    def after_retry(state: State) -> str:
        action = state["decision"]["action"]
        return "accept" if action == "retry" else "cancel" if action == "cancel" else "retry_prompt"

    # ---- דחיית שאר ההצעות (interrupt נפרד) --------------------------------

    # מדווח שההצעה אושרה ושואל בנפרד אם לדחות את השאר (מדגיש שאי אפשר לבטל).
    def reject_prompt(state: State) -> dict:
        others = [p for p in state["proposals"] if p["id"] != state["chosen_id"]]
        text = messages.accepted(_chosen_name(state)) + " " + messages.reject_question(len(others))
        return {"messages": [_say(text)]}

    # עוצר וממתין להחלטה אם לדחות את השאר (interrupt). אישור אחד לא תקף לפעולה אחרת.
    def reject_wait(state: State) -> dict:
        others = [p for p in state["proposals"] if p["id"] != state["chosen_id"]]
        resume = interrupt(
            {
                "kind": "reject_others",
                "data": {"count": len(others), "names": [p["display_name"] for p in others]},
                "allowed_actions": ["reject_others", "keep_others"],
            }
        )
        return {"decision": {"action": resume.get("action"), "payload": {}}}

    # מחליט: לדחות, להשאיר, או הודעה אם לא הובן.
    def after_reject_wait(state: State) -> str:
        action = state["decision"]["action"]
        return action if action in ("reject_others", "keep_others") else "reject_notice"

    # מודיע שלא הובנה ההחלטה וחוזר לשאלה.
    def reject_notice(state: State) -> dict:
        return {"messages": [_say(messages.UNCLEAR_ANSWER)]}

    # דוחה כל הצעה ממתינה אחרת. שולף מחדש כדי לא לפעול על נתונים מיושנים. כשל חלקי מדווח ולא מנוסה שוב.
    def reject_others(state: State) -> dict:
        chosen, rejected, failed = state["chosen_id"], [], []
        try:
            targets = [
                p for p in site.list_proposals(state["job_id"])
                if p["id"] != chosen and p["status"] == "pending"
            ]
        except (SiteApiError, SiteApiAmbiguous):
            failed = [p["display_name"] or messages.NOT_SPECIFIED for p in state["proposals"] if p["id"] != chosen]
            targets = []
        for proposal in targets:
            name = (proposal.get("designer") or {}).get("display_name") or messages.NOT_SPECIFIED
            try:
                site.decide_proposal(proposal["id"], "rejected")
                rejected.append(name)
            except (SiteApiError, SiteApiAmbiguous):
                failed.append(name)
        return {
            "reject_results": {"rejected": rejected, "failed": failed},
            "task_status": "done",
            "messages": [_say(messages.reject_result(rejected, failed))],
        }

    # המשתמשת בחרה להשאיר את שאר ההצעות כמו שהן.
    def keep_others(state: State) -> dict:
        return {"task_status": "done", "messages": [_say(messages.KEPT_OTHERS)]}

    # מסמן שהמשימה בוטלה ומודיע שלא בוצעה שום פעולה.
    def cancel(state: State) -> dict:
        return {"task_status": "cancelled", "messages": [_say(messages.CANCELLED)]}

    # ---- בניית הגרף ------------------------------------------------------
    graph = StateGraph(State)
    for name, node in [
        ("fetch_jobs", fetch_jobs), ("no_jobs", no_jobs), ("single_job", single_job),
        ("job_prompt", job_prompt), ("job_wait", job_wait), ("set_job", set_job),
        ("fetch_proposals", fetch_proposals), ("fetch_failed", fetch_failed),
        ("no_proposals", no_proposals), ("analyze", analyze), ("select_wait", select_wait),
        ("select_notice", select_notice), ("accept", accept), ("finish", finish),
        ("stale", stale), ("accept_rejected", accept_rejected), ("retry_prompt", retry_prompt),
        ("retry_wait", retry_wait), ("reject_prompt", reject_prompt), ("reject_wait", reject_wait),
        ("reject_notice", reject_notice), ("reject_others", reject_others),
        ("keep_others", keep_others), ("cancel", cancel),
    ]:
        graph.add_node(name, node)

    graph.add_edge(START, "fetch_jobs")
    graph.add_conditional_edges("fetch_jobs", after_jobs, ["no_jobs", "single_job", "job_prompt"])
    graph.add_edge("single_job", "fetch_proposals")
    graph.add_edge("job_prompt", "job_wait")
    graph.add_conditional_edges("job_wait", after_job_wait, ["cancel", "set_job", "job_prompt"])
    graph.add_edge("set_job", "fetch_proposals")
    graph.add_conditional_edges(
        "fetch_proposals", after_fetch, ["fetch_failed", "no_proposals", "analyze"]
    )
    graph.add_edge("analyze", "select_wait")
    graph.add_conditional_edges("select_wait", after_select, ["cancel", "accept", "select_notice"])
    graph.add_edge("select_notice", "select_wait")
    graph.add_conditional_edges(
        "accept", after_accept, ["reject_prompt", "finish", "stale", "retry_prompt", "accept_rejected"]
    )
    graph.add_edge("retry_prompt", "retry_wait")
    graph.add_conditional_edges("retry_wait", after_retry, ["accept", "cancel", "retry_prompt"])
    graph.add_edge("reject_prompt", "reject_wait")
    graph.add_conditional_edges(
        "reject_wait", after_reject_wait, ["reject_others", "keep_others", "reject_notice"]
    )
    graph.add_edge("reject_notice", "reject_wait")
    for name in ("no_jobs", "fetch_failed", "no_proposals", "finish", "stale", "accept_rejected",
                 "reject_others", "keep_others", "cancel"):
        graph.add_edge(name, END)
    return graph.compile()
