"""נתוני דוגמה לאתר המזויף (להדגמה ולבדיקה ידנית, לא לפרודקשן).

מכינים מודעה פתוחה אחת של user-1 ושלוש הצעות, כדי שזרימה 2 תעבוד בהדגמה.
לגרפיקאית "נועה" יש בכוונה טלפון בהודעה (להדגמת הסתרת פרטי קשר), ולא צוינו לה מחיר וזמן אספקה (להדגמת "לא צוין").
"""
from app.site_api.mock import MockSiteApi


# מנקה את האתר המזויף ומכינה בו מחדש את נתוני ההדגמה.
def seed_site(site: MockSiteApi, user_id: str = "user-1") -> None:
    site.jobs.clear()
    site.proposals.clear()
    job = site.seed_job(user_id, title="לוגו לחנות פרחים", category="logo", budget=800,
                        description="לוגו לחנות פרחים קטנה בתל אביב")
    site.seed_proposal(job["id"], "דנה", price=700, delivery_hours=48, categories=["logo"],
                       message="אשמח לעצב לך לוגו עדין. תיק עבודות באתר שלי.", bio="מעצבת לוגואים 6 שנים",
                       portfolio_url="https://example.com/dana")
    site.seed_proposal(job["id"], "רוני", price=1200, delivery_hours=24, categories=["flyer", "banner"],
                       message="מעצב פליירים ובאנרים, יכול גם לוגו.")
    site.seed_proposal(job["id"], "נועה", message="אפשר לדבר בטלפון 052-1234567")
