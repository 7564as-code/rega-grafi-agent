"""כל הטקסטים הקבועים בעברית שהסוכן אומר.

הם נשמרים במקום אחד כדי שיהיה קל לערוך ניסוח בלי לחפש בקוד.
הטון: חם, ידידותי ועוזר, בלי נימה מחמירה. הפנייה היא בלשון ניטרלית (למשל "אפשר...", "רוצים...").
"""

NOT_SPECIFIED = "לא צוין"

BUTTONS_ONLY = "את הפעולה הזאת עדיף לאשר בלחיצה על הכפתור, כדי שלא יקרה משהו בטעות."
OFF_TOPIC_REPLY = "אשמח לעזור בפרסום מודעה או בבחירת גרפיקאית. במה נתחיל?"
TEXT_BLOCKED_NOTICE = (
    "כדי להמשיך בשיחה הזאת אפשר להשתמש בכפתורים (אישור, עריכה או ביטול). "
    "אחרי שנסיים אפשר להתחיל שיחה חדשה ולכתוב חופשי."
)
UNCLEAR_INTENT = "לא בטוח שהבנתי. רוצים לפרסם מודעה חדשה, או לבחור גרפיקאית מתוך ההצעות שהתקבלו?"
CHOOSE_DESIGNER_UNAVAILABLE = "בחירת גרפיקאית תהיה זמינה כאן בקרוב."
UNCLEAR_ANSWER = "לא הצלחתי להבין, אפשר ללחוץ על אחד הכפתורים או לכתוב במילים שלכם מה תרצו לשנות."
REWRITE_LIMIT = "ניסחנו כבר כמה פעמים. עכשיו אפשר לערוך את המודעה בעצמכם, לאשר אותה כמו שהיא, או לבטל."
EDIT_DONE = "עדכנתי את המודעה לפי העריכה. הנה הגרסה החדשה:"
CANCELLED = "אין בעיה, ביטלתי ולא פורסם דבר. אפשר להתחיל מחדש מתי שנוח."
PUBLISH_UNCERTAIN = "לא הצלחתי לוודא אם המודעה פורסמה, ולא מצאתי מודעה זהה בחשבון. לנסות לפרסם שוב?"
DRAFT_INTRO = "הכנתי מודעה! הנה ההצעה שלי. אפשר לאשר אותה, לערוך, לבקש ניסוח אחר או לבטל:"

# שמות השדות בעברית, להצגה.
FIELD_LABELS = {
    "title": "כותרת",
    "description": "תיאור",
    "category": "קטגוריה",
    "budget": "תקציב",
    "deadline": "מועד",
}

# שמות הקטגוריות בעברית, להצגה.
CATEGORY_LABELS = {
    "logo": "לוגו",
    "flyer": "פלייר",
    "banner": "באנר",
    "social": "רשתות חברתיות",
    "video": "וידאו",
    "ad": "פרסומת",
    "other": "אחר",
}

# ---- זרימה 2: בחירת גרפיקאית ----------------------------------------------

NO_OPEN_JOBS = "כרגע אין מודעות פתוחות, ולכן עוד אין הצעות לבחור מהן. אחרי פרסום מודעה אפשר לחזור לכאן."
CHOOSE_JOB_PROMPT = "באיזו מודעה נטפל? אפשר לבחור מהרשימה:"
FETCH_FAILED = "לא הצלחתי לטעון את ההצעות כרגע. אפשר לנסות שוב בעוד רגע."
SELECT_INVALID = "לא מצאתי את ההצעה שנבחרה. אפשר לבחור שוב מהרשימה."
ACCEPT_STALE = (
    "נראה שההצעה כבר טופלה או השתנתה, ולכן לא שלחתי שום דבר. "
    "אפשר להתחיל מחדש ולראות את המצב העדכני."
)
ACCEPT_UNCERTAIN = "לא הצלחתי לוודא אם ההצעה אושרה. לנסות לאשר שוב?"
KEPT_OTHERS = "בסדר, השארתי את שאר ההצעות כמו שהן."


# טקסט שמציג ערך אם הוא קיים, או "לא צוין".
def _or_unspecified(value, suffix: str = "") -> str:
    return f"{value}{suffix}" if value not in (None, "") else NOT_SPECIFIED


# שורה קצרה שמתארת הצעה: שם, מחיר וזמן אספקה (נתון חסר מוצג "לא צוין").
def describe_proposal(proposal: dict) -> str:
    name = _or_unspecified(proposal.get("display_name"))
    price = _or_unspecified(proposal.get("price"), " ₪")
    hours = _or_unspecified(proposal.get("delivery_hours"), " שעות")
    return f"{name} (מחיר: {price}, זמן אספקה: {hours})"


# רשימת מודעות פתוחות להצגה לבחירה.
def format_job_list(jobs: list[dict]) -> str:
    lines = [f"{index}. {job.get('title')}" for index, job in enumerate(jobs, start=1)]
    return CHOOSE_JOB_PROMPT + "\n" + "\n".join(lines)


# ההודעה כשאין עדיין הצעות למודעה.
def no_proposals(job_title: str) -> str:
    return f'עוד לא הגיעו הצעות למודעה "{job_title}". כשיגיעו, אפשר לחזור לכאן ואעזור להשוות ביניהן.'


# ההודעה כשיש מודעה אחת והיא נבחרה אוטומטית.
def single_job_selected(job_title: str) -> str:
    return f'מצוין, נעבוד על המודעה "{job_title}".'


# מציגה את ניתוח ההצעות: הגרפיקאית שנראית הכי מתאימה, למה, מה כדאי לדעת, ודירוג קצר של האחרות.
def format_analysis(proposals_by_id: dict, analysis: dict) -> str:
    best = proposals_by_id[analysis["best_id"]]
    lines = [
        f"הגרפיקאית שנראית לי הכי מתאימה: {describe_proposal(best)}",
        f"למה: {analysis.get('best_reason') or NOT_SPECIFIED}",
        f"מה כדאי לדעת: {analysis.get('best_cons') or NOT_SPECIFIED}",
    ]
    if analysis.get("ranking"):
        lines.append("ככה נראות שאר ההצעות:")
        for index, item in enumerate(analysis["ranking"], start=2):
            lines.append(f"{index}. {describe_proposal(proposals_by_id[item['id']])}: {item.get('reason') or NOT_SPECIFIED}")
    lines.append("אפשר לבחור את המומלצת או כל הצעה אחרת בכפתורים.")
    return "\n".join(lines)


# מדווחת שהצעה אושרה.
def accepted(name: str | None) -> str:
    return f"מעולה, אישרתי את ההצעה של {_or_unspecified(name)}."


# מדווחת שהאתר לא הצליח לאשר את ההצעה, ולמה.
def accept_rejected(message: str) -> str:
    return f"האתר לא הצליח לאשר את ההצעה: {message}."


# השאלה אם לדחות את שאר ההצעות. מסבירה בעדינות שאי אפשר לבטל דחייה.
def reject_question(count: int) -> str:
    return (
        f"לדחות גם את שאר {count} ההצעות הממתינות? "
        "כדאי לדעת שאת הדחייה אי אפשר לבטל, ולא יהיה אפשר לבחור בהן אחר כך."
    )


# מסכמת את תוצאת הדחייה: מי נדחתה ומי לא.
def reject_result(rejected: list[str], failed: list[str]) -> str:
    text = f"דחיתי {len(rejected)} הצעות."
    if failed:
        text += f" את אלה לא הצלחתי לדחות: {', '.join(failed)}. לא ניסיתי שוב, כדי לא לשנות דברים בלי אישור."
    return text


# ההודעה ששואלת על הפרטים שחסרים כדי להכין את המודעה.
def ask_missing(labels: list[str]) -> str:
    return f"כדי להכין את המודעה אצטרך עוד: {', '.join(labels)}. אפשר לכתוב אותם כאן?"


# ההודעה שמסבירה למה העריכה לא נשמרה (רשימת השגיאות).
def edit_invalid(errors: list[str]) -> str:
    return "לא הצלחתי לשמור את העריכה: " + "; ".join(errors) + ". אפשר לתקן ולנסות שוב."


# ההודעה שמדווחת שהאתר לא קיבל את המודעה, ומסבירה למה.
def publish_rejected(message: str) -> str:
    return f"האתר לא קיבל את המודעה: {message}. אפשר לערוך ולנסות שוב."


# ההודעה שמדווחת שהמודעה פורסמה, ומחזירה קישור אליה.
def published(url: str) -> str:
    return f"המודעה פורסמה! הנה הקישור: {url}"


# מסבירה אילו שדות השתנו בעקבות בקשת תיקון, עם הערך הקודם והחדש.
def changed_fields(old: dict, new: dict, fields: list[str]) -> str:
    # ממירה ערך של שדה לטקסט להצגה.
    def show(field: str, value) -> str:
        if value is None:
            return NOT_SPECIFIED
        if field == "deadline":
            return str(value)[:10]
        if field == "category":
            return CATEGORY_LABELS.get(value, NOT_SPECIFIED)
        return f"{value} ₪"

    parts = [f"{FIELD_LABELS[f]}: מ-{show(f, old.get(f))} ל-{show(f, new.get(f))}" for f in fields]
    return "שיניתי את " + "; ".join(parts) + "."


# מעצבת את המודעה כטקסט קריא להצגה. שדה שלא צוין מוצג כ"לא צוין".
def format_draft(draft: dict, intro: str = DRAFT_INTRO) -> str:
    # ממירה סכום לטקסט עם סימן שקל, או "לא צוין" אם אין.
    def money(value) -> str:
        if value is None:
            return NOT_SPECIFIED
        number = float(value)
        return f"{int(number)} ₪" if number == int(number) else f"{number} ₪"

    deadline = draft.get("deadline")
    deadline_text = deadline[:10] if deadline else NOT_SPECIFIED
    category = CATEGORY_LABELS.get(draft.get("category"), NOT_SPECIFIED)
    return (
        f"{intro}\n"
        f"כותרת: {draft.get('title') or NOT_SPECIFIED}\n"
        f"תיאור: {draft.get('description') or NOT_SPECIFIED}\n"
        f"קטגוריה: {category}\n"
        f"תקציב: {money(draft.get('budget'))}\n"
        f"מועד: {deadline_text}"
    )
