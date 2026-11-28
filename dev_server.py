"""שרת פיתוח לבדיקה בדפדפן (בלי להתקין שום חבילה: משתמש רק בספריית Python הרגילה).

הוא מגיש את הצ'אט (client/index.html) ומממש את אותם endpoints של החוזה שאושר:
  POST /agent/threads                    פתיחת שיחה חדשה
  POST /agent/threads/{id}/messages      הודעה או החלטה
  GET  /agent/threads/{id}               היסטוריה ומצב
כך שהצ'אט עובד כמו שהוא גם מול שרת FastAPI בהמשך.

בשרת הפיתוח: האתר מזויף (שום דבר לא מתפרסם), וההזדהות מדומה לפי הכותרת X-Dev-User (user-1 או user-2).
השרת מיועד להרצה מקומית בלבד (מאזין ל-127.0.0.1) ואינו שרת פרודקשן.

  .\\.venv\\Scripts\\python.exe dev_server.py            (Gemini אמיתי, דורש מפתח ב-agent/.env)
  .\\.venv\\Scripts\\python.exe dev_server.py --fake     (מודל מזויף, בלי מפתח ובלי רשת)
ואז לפתוח בדפדפן: http://127.0.0.1:8000
"""
import json
import os
import re
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402

from app.config import load_settings  # noqa: E402
from app.context import request_cookie  # noqa: E402
from app.demo_data import seed_site  # noqa: E402
from app.deps import Deps  # noqa: E402
from app.gemini_llm import GeminiLLM  # noqa: E402
from app.graphs.parent import build_graph  # noqa: E402
from app.llm import FakeLLM  # noqa: E402
from app.service import AgentService, ServiceError  # noqa: E402
from app.tracing import configure_tracing  # noqa: E402
from app.site_api.mock import MockSiteApi  # noqa: E402

CLIENT_FILE = Path(__file__).parent / "client" / "index.html"
DEV_USERS = ("user-1", "user-2")
THREAD_RE = re.compile(r"^/agent/threads/([0-9a-fA-F-]{36})$")
MESSAGES_RE = re.compile(r"^/agent/threads/([0-9a-fA-F-]{36})/messages$")

service: AgentService
site: MockSiteApi
mode_label = ""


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


# מטפל בבקשות HTTP: מנתב ל-endpoints של השירות ומחזיר JSON בפורמט החוזה.
class Handler(BaseHTTPRequestHandler):
    # שולחת תשובת JSON עם סטטוס.
    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    # שולחת שגיאה בפורמט החוזה: {"error": {"code", "message"}}. בשרת הפיתוח מוסיפה גם "detail" טכני.
    def _error(self, status: int, code: str, message: str, detail: str | None = None) -> None:
        error = {"code": code, "message": message}
        if detail:
            error["detail"] = detail
            print(f"  [{code}] {detail}")
        self._json(status, {"error": error})

    # קוראת את גוף הבקשה כ-JSON (אובייקט). גוף לא תקין = שגיאת ולידציה.
    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        try:
            data = json.loads((self.rfile.read(length) or b"{}").decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ServiceError(400, "VALIDATION_ERROR", "גוף הבקשה אינו JSON תקין (נדרש UTF-8)") from error
        if not isinstance(data, dict):
            raise ServiceError(400, "VALIDATION_ERROR", "גוף הבקשה חייב להיות אובייקט")
        return data

    # קובעת מי המשתמשת (הזדהות מדומה) ושמה את "הקוקי" של האתר המזויף בהקשר הבקשה.
    def _user(self) -> str:
        user = self.headers.get("X-Dev-User", "user-1")
        if user not in DEV_USERS:
            raise ServiceError(401, "UNAUTHORIZED", "משתמשת לא מוכרת")
        request_cookie.set(f"mock_user={user}")
        return user

    # מריצה פעולה ומחזירה את התוצאה, או מתרגמת שגיאה לתשובת שגיאה בפורמט החוזה.
    def _handle(self, action) -> None:
        try:
            self._json(200, action())
        except ServiceError as error:
            self._error(error.status, error.code, error.message, error.detail)
        except Exception:
            traceback.print_exc()
            self._error(500, "INTERNAL_ERROR", "תקלה בשרת")

    # GET: דף הצ'אט, מידע על המצב, וקריאת שיחה.
    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            body = CLIENT_FILE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path == "/favicon.ico":  # אין לנו אייקון: מחזירים "אין תוכן" כדי שלא תופיע שגיאת 404 בדפדפן
            self.send_response(204)
            self.end_headers()
        elif path == "/dev/info":
            self._json(200, {"mode": mode_label, "users": list(DEV_USERS)})
        elif THREAD_RE.match(path):
            self._handle(lambda: service.get_thread(self._user(), THREAD_RE.match(path).group(1)))
        else:
            self._error(404, "NOT_FOUND", "הנתיב לא נמצא")

    # POST: פתיחת שיחה, שליחת הודעה או החלטה, ואיפוס נתוני ההדגמה.
    def do_POST(self) -> None:
        path = self.path.split("?")[0]
        if path == "/agent/threads":
            self._handle(lambda: service.start_thread(self._user(), self._body().get("text")))
        elif MESSAGES_RE.match(path):
            self._handle(lambda: service.send(self._user(), MESSAGES_RE.match(path).group(1), self._body()))
        elif path == "/dev/reset":
            seed_site(site)
            service.reset()
            self._json(200, {"data": {"ok": True}})
        else:
            self._error(404, "NOT_FOUND", "הנתיב לא נמצא")

    # מדפיסה שורת לוג קצרה (בלי תוכן הודעות וללא כותרות).
    def log_message(self, format: str, *args) -> None:
        print(f"{self.command} {self.path.split('?')[0]} -> {args[1] if len(args) > 1 else ''}")


# מרכיבה את השירות ומפעילה את השרת.
def main() -> None:
    global service, site, mode_label
    load_env_file()
    tracing = configure_tracing()
    settings = load_settings()
    use_fake = "--fake" in sys.argv or settings.use_fake_llm
    if not use_fake and not os.environ.get("GOOGLE_API_KEY"):
        print("GOOGLE_API_KEY לא נמצא ב-agent\\.env. אפשר להריץ עם --fake בלי מפתח.")
        return
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8000

    llm = FakeLLM() if use_fake else GeminiLLM(settings.llm_model, max_retries=settings.llm_max_retries)
    site = MockSiteApi()
    seed_site(site)
    deps = Deps(llm=llm, site_api=site, settings=settings)
    service = AgentService(deps, build_graph(deps, InMemorySaver()))
    mode_label = "fake LLM" if use_fake else settings.llm_model

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"מצב: {mode_label} | אתר מזויף | LangSmith tracing: {'פעיל' if tracing else 'כבוי'} "
          f"| http://127.0.0.1:{port} | עצירה: Ctrl+C")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nלהתראות.")


if __name__ == "__main__":
    main()
