"""הקשר של הבקשה הנוכחית (הקוקי של המשתמשת).

הלקוח של ה-API של האתר צריך את הקוקי של המשתמשת כדי לפעול בשמה.
אסור לשמור את הקוקי ב-state של הגרף או ב-config, כי שניהם נשמרים ב-checkpoints
בבסיס הנתונים (זה נבדק בבדיקה א). לכן הוא נשמר ב-ContextVar: משתנה שחי רק בזיכרון
ורק לאורך הבקשה הנוכחית, ולא נכתב לשום מקום.
"""
import contextvars

# הקוקי של הבקשה הנוכחית. נקבע בתחילת בקשה ומתאפס בסופה.
request_cookie: contextvars.ContextVar[str] = contextvars.ContextVar("request_cookie", default="")
