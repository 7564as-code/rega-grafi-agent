"""בדיקת היתכנות א2 (חד-פעמית): דרכים להעביר קוקי לצעד בגרף בלי שיישמר ב-checkpoints.

בודקת משתנה הקשר (ContextVar) בצעד סינכרוני ואסינכרוני, ומפתח config שמתחיל ב-"__".
התוצאה: ContextVar עובד בשני המקרים ולא נשמר, ולכן הוא הדרך שבחרנו (app/context.py).
"""
import contextvars
from typing import TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

SECRET = "FAKE_COOKIE_VALUE_12345"
request_cookie: contextvars.ContextVar[str] = contextvars.ContextVar("request_cookie", default="")


# מבנה ה-state של הבדיקה: שדה אחד שמתעד מה הצעד ראה.
class State(TypedDict, total=False):
    seen: str


# צעד סינכרוני: בודק אם הקוקי נראה לו דרך ContextVar.
def sync_node(state: State) -> dict:
    return {"seen": f"contextvar visible in sync node: {request_cookie.get() == SECRET}"}


# צעד אסינכרוני: בודק אם הקוקי נראה לו דרך ContextVar.
async def async_node(state: State) -> dict:
    return {"seen": f"contextvar visible in async node: {request_cookie.get() == SECRET}"}


# בודקת אם הסוד מופיע איפשהו בנתונים שנשמרו ב-checkpointer.
def stored_anywhere(saver: InMemorySaver) -> bool:
    return any(SECRET.encode() in repr(v).encode() for v in saver.storage.values())


# בונה גרף קטן עם צעד אחד ו-checkpointer בזיכרון.
def build(node):
    g = StateGraph(State)
    g.add_node("n", node)
    g.add_edge(START, "n")
    g.add_edge("n", END)
    saver = InMemorySaver()
    return g.compile(checkpointer=saver), saver


# מריצה את שלוש הבדיקות ומדפיסה לכל אחת אם הצעד ראה את הקוקי ואם הוא נשמר.
def main() -> None:
    # 1) contextvar, sync node
    graph, saver = build(sync_node)
    token = request_cookie.set(SECRET)
    try:
        out = graph.invoke({}, {"configurable": {"thread_id": "a"}})
    finally:
        request_cookie.reset(token)
    print("1) sync node :", out["seen"], "| stored:", stored_anywhere(saver))

    # 2) contextvar, async node
    import asyncio

    graph, saver = build(async_node)

    # מריצה את הגרף האסינכרוני עם הקוקי ב-ContextVar, ומאפסת אותו בסוף.
    async def run_async():
        token = request_cookie.set(SECRET)
        try:
            return await graph.ainvoke({}, {"configurable": {"thread_id": "b"}})
        finally:
            request_cookie.reset(token)

    out = asyncio.run(run_async())
    print("2) async node:", out["seen"], "| stored:", stored_anywhere(saver))

    # 3) config key starting with double underscore
    # צעד שקורא את הקוקי ממפתח config שמתחיל ב-"__".
    def cfg_node(state: State, config) -> dict:
        return {"seen": f"config value visible: {config['configurable'].get('__cookie') == SECRET}"}

    graph, saver = build(cfg_node)
    out = graph.invoke({}, {"configurable": {"thread_id": "c", "__cookie": SECRET}})
    print("3) '__cookie' key:", out["seen"], "| stored:", stored_anywhere(saver))


if __name__ == "__main__":
    main()
