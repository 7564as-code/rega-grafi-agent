"""בדיקת היתכנות א (חד-פעמית): גרף אב + תת-גרף + interrupt והמשך + לולאה, הכול בזיכרון.

בודקת גם אם ערך שמועבר ב-config["configurable"] (קוקי מדומה) נשמר בתוך ה-checkpoints.
התוצאה: כן, הוא נשמר ב-metadata, ולכן הקוקי עובר דרך ContextVar (ראו app/context.py).
אין כאן רשת ואין סודות. הקובץ נשמר כתיעוד של הבדיקה.
"""
from typing import TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

FAKE_COOKIE = "FAKE_COOKIE_VALUE_12345"


# מבנה ה-state של הבדיקה (השדות שנשמרים בין צעדים).
class State(TypedDict, total=False):
    text: str
    intent: str
    draft: str
    decision: str
    revisions: int
    result: str


# ---- subgraph: post_job -------------------------------------------------
# צעד ניסוח: יוצר טיוטה וסופר גרסאות.
def draft_node(state: State) -> dict:
    n = state.get("revisions", 0)
    return {"draft": f"draft v{n} of: {state['text']}", "revisions": n + 1}


# צעד אישור: עוצר (interrupt) וממתין להחלטה של המשתמשת.
def approval_node(state: State) -> dict:
    decision = interrupt({"kind": "approve_ad", "data": state["draft"]})
    return {"decision": decision}


# מחליטה לאן ממשיכים אחרי ההחלטה: פרסום, ניסוח מחדש (לולאה), או סיום.
def after_approval(state: State) -> str:
    return {"approve": "publish", "rewrite": "draft"}.get(state["decision"], END)


# צעד פרסום מדומה: מראה שצעד יכול לקרוא את הקוקי מתוך config בזמן ריצה.
def publish_node(state: State, config) -> dict:
    # Shows that the node can read the cookie from config at run time.
    has_cookie = config["configurable"].get("cookie") == FAKE_COOKIE
    return {"result": f"published (cookie visible in node: {has_cookie})"}


sub = StateGraph(State)
sub.add_node("draft", draft_node)
sub.add_node("approval", approval_node)
sub.add_node("publish", publish_node)
sub.add_edge(START, "draft")
sub.add_edge("draft", "approval")
sub.add_conditional_edges("approval", after_approval, ["publish", "draft", END])
sub.add_edge("publish", END)
post_job = sub.compile()  # inherits the parent's checkpointer


# ---- parent graph: router -----------------------------------------------
# צעד ניתוב בגרף האב: מסווג את ההודעה לפרסום מודעה או לנושא זר.
def router(state: State) -> dict:
    return {"intent": "off_topic" if "weather" in state["text"] else "post_job"}


# צעד שעונה תשובה קבועה על נושא זר.
def off_topic_node(state: State) -> dict:
    return {"result": "fixed off-topic reply"}


parent = StateGraph(State)
parent.add_node("router", router)
parent.add_node("post_job", post_job)
parent.add_node("off_topic", off_topic_node)
parent.add_edge(START, "router")
parent.add_conditional_edges(
    "router", lambda s: s["intent"], {"post_job": "post_job", "off_topic": "off_topic"}
)
parent.add_edge("post_job", END)
parent.add_edge("off_topic", END)

saver = InMemorySaver()
graph = parent.compile(checkpointer=saver)


# מריצה את כל תרחישי הבדיקה ומדפיסה את התוצאות (כולל אם הקוקי נשמר ב-checkpoints).
def run() -> None:
    config = {"configurable": {"thread_id": "t1", "cookie": FAKE_COOKIE}}

    print("1) start")
    out = graph.invoke({"text": "logo for flower shop"}, config)
    print("   interrupt:", out.get("__interrupt__"))

    print("2) resume with 'rewrite' (loop back to draft)")
    out = graph.invoke(Command(resume="rewrite"), config)
    print("   interrupt:", out.get("__interrupt__"))

    print("3) resume with 'approve'")
    out = graph.invoke(Command(resume="approve"), config)
    print("   result:", out.get("result"), "| revisions:", out.get("revisions"))

    print("4) off-topic branch on a different thread")
    cfg2 = {"configurable": {"thread_id": "t2", "cookie": FAKE_COOKIE}}
    out = graph.invoke({"text": "what is the weather"}, cfg2)
    print("   result:", out.get("result"))

    print("5) is the fake cookie stored in the checkpoints?")
    found_in = set()
    for tid in ("t1", "t2"):
        for tup in saver.list({"configurable": {"thread_id": tid}}):
            for name, part in (
                ("config", tup.config),
                ("metadata", tup.metadata),
                ("checkpoint", tup.checkpoint),
                ("pending_writes", tup.pending_writes),
            ):
                if FAKE_COOKIE in repr(part):
                    found_in.add(name)
    raw_found = any(FAKE_COOKIE.encode() in repr(v).encode() for v in saver.storage.values())
    print("   found in parts:", sorted(found_in) or "none")
    print("   found anywhere in raw storage repr:", raw_found)


if __name__ == "__main__":
    run()
