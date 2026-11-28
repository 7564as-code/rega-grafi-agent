"""גרף האב: מנתב הודעה חדשה לזרימה המתאימה (פרסום מודעה או בחירת גרפיקאית), או עונה בטקסט קבוע.
"""
from langgraph.graph import END, START, StateGraph

from app import messages
from app.deps import Deps
from app.graphs.choose_designer import build_choose_designer
from app.graphs.post_job import build_post_job
from app.graphs.state import State


# יוצרת הודעה של הסוכן בפורמט שנשמר ברשימת ההודעות.
def _say(text: str) -> dict:
    return {"role": "assistant", "text": text}


# מחזירה את הטקסט האחרון שהמשתמשת כתבה (או טקסט ריק אם אין).
def _last_user_text(state: State) -> str:
    for message in reversed(state.get("messages", [])):
        if message["role"] == "user":
            return message["text"]
    return ""


# בונה ומחזירה את גרף האב המלא (עם checkpointer לשמירת מצב, אם ניתן).
def build_graph(deps: Deps, checkpointer=None):
    llm, settings = deps.llm, deps.settings

    # מסווג את ההודעה לפי כוונה. הודעה רלוונטית מאפסת את מונה "לא קשור" ואת ההודעה על חסימה.
    def router(state: State) -> dict:
        intent = llm.classify_intent(_last_user_text(state))
        update: dict = {"intent": intent}
        if intent in ("post_job", "choose_designer"):
            update.update({"offtopic_streak": 0, "notice": ""})
        return update

    # בוחר לאן ממשיכים לפי הכוונה שסווגה (כוונה לא מוכרת נחשבת "לא ברור").
    def route(state: State) -> str:
        return {
            "post_job": "post_job",
            "choose_designer": "choose_designer",
            "off_topic": "off_topic",
        }.get(state["intent"], "unclear")

    # עונה בתשובה קבועה על נושא זר, וסופר הודעות כאלה ברצף. בהגעה לסף מסמן חסימת טקסט חופשי.
    def off_topic(state: State) -> dict:
        streak = state.get("offtopic_streak", 0) + 1
        update: dict = {"offtopic_streak": streak, "messages": [_say(messages.OFF_TOPIC_REPLY)]}
        if streak >= settings.max_offtopic_streak:
            update["notice"] = "text_blocked"
        return update

    # מבקש הבהרה כשלא ברור מה רוצים. לא נספר כ"לא קשור", כי ייתכן שזו בקשה אמיתית שלא הובנה.
    def unclear(state: State) -> dict:
        return {"messages": [_say(messages.UNCLEAR_INTENT)]}

    graph = StateGraph(State)
    graph.add_node("router", router)
    graph.add_node("post_job", build_post_job(deps))
    graph.add_node("choose_designer", build_choose_designer(deps))
    graph.add_node("off_topic", off_topic)
    graph.add_node("unclear", unclear)

    graph.add_edge(START, "router")
    graph.add_conditional_edges(
        "router", route, ["post_job", "choose_designer", "off_topic", "unclear"]
    )
    for name in ("post_job", "choose_designer", "off_topic", "unclear"):
        graph.add_edge(name, END)
    return graph.compile(checkpointer=checkpointer)
