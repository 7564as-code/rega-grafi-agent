"""התלויות שהגרפים משתמשים בהן, מוזרקות מבחוץ.

במקום שהגרף ייצור בעצמו את המודל ואת הלקוח של האתר, הוא מקבל אותם מבחוץ.
כך אפשר בבדיקות להחליף אותם ב-fake LLM וב-mock של ה-API.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from app.config import Settings
from app.llm import LLM
from app.site_api.base import SiteApi


# מחזירה את הזמן הנוכחי ב-UTC (ברירת המחדל של "השעון"; בבדיקות מחליפים בשעון קבוע).
def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# אוסף את כל מה שהגרפים צריכים: המודל, הלקוח של האתר, ההגדרות והשעון.
@dataclass
class Deps:
    llm: LLM
    site_api: SiteApi
    settings: Settings
    now: Callable[[], datetime] = _utcnow

    # בונה את הקישור לדף המודעה באתר. הנתיב באתר הוא /jobs/:id (מ-RegaGrafi-web/src/routs.tsx).
    def job_url(self, job_id: str) -> str:
        return f"{self.settings.site_public_url.rstrip('/')}/jobs/{job_id}"
