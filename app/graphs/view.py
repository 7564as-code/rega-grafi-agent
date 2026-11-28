"""קריאת המצב הנוכחי של שיחה, כולל תת-גרף שעצור באמצע.

כשזרימה (תת-גרף) מחכה בתוך interrupt, ההודעות והשדות החדשים שלה עדיין לא מופיעים
בערכים של גרף האב. שכבת ה-API (היסטוריה, וההחלטה הממתינה) חייבת לקרוא דרך הקובץ הזה.
"""
from dataclasses import dataclass


# תמונת מצב של שיחה: הערכים הנוכחיים, והשאלה הממתינה (אם יש).
@dataclass
class ThreadView:
    values: dict
    pending: dict | None  # {"interrupt_id", "kind", "data", "allowed_actions"} או None


# יורדת לתוך תת-הגרף העצור (אם יש) ומחזירה את הערכים העדכניים ביותר שלו.
def _innermost(snapshot):
    values = dict(snapshot.values)
    for task in snapshot.tasks:
        if task.state is not None:
            return _innermost(task.state)
    return values


# קוראת את מצב השיחה הנוכחי ואת השאלה הממתינה, גם כשהגרף עצור בתוך תת-גרף.
def read_thread(graph, config: dict) -> ThreadView:
    snapshot = graph.get_state(config, subgraphs=True)
    values = _innermost(snapshot)

    pending = None
    if snapshot.interrupts:
        interrupt = snapshot.interrupts[0]
        payload = interrupt.value
        pending = {
            "interrupt_id": interrupt.id,
            "kind": payload["kind"],
            "data": payload.get("data", {}),
            "allowed_actions": payload.get("allowed_actions", []),
        }
    return ThreadView(values=values, pending=pending)
