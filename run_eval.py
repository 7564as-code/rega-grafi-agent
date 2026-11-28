"""הרצת ההערכה האוטומטית של הסוכן על הדאטהסט (evals/dataset.py).

שלושה מצבים:
  1) ברירת מחדל: Gemini אמיתי + העלאה ל-LangSmith (דאטהסט, evaluate(), tracing). דורש מפתחות ב-agent/.env.
       .\\.venv\\Scripts\\python.exe run_eval.py
  2) --local: Gemini אמיתי, בלי LangSmith (מדפיס סיכום בטרמינל). דורש רק GOOGLE_API_KEY.
       .\\.venv\\Scripts\\python.exe run_eval.py --local
  3) --fake: מודל מזויף, בלי רשת ובלי מפתחות (בודק שהתשתית עובדת; לא בודק איכות; בלי שופט LLM).
       .\\.venv\\Scripts\\python.exe run_eval.py --fake

אפשרויות: --limit N (רק N הדוגמאות הראשונות), --model שם_מודל (במקום LLM_MODEL),
--pause שניות (הפסקה לפני כל דוגמה; להגדיל אם יש שגיאות של מגבלת קצב).
בין קריאות יש הפסקות קצרות כדי לא לחרוג ממגבלת הקצב של התוכנית החינמית.
"""
import os
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from app.config import load_settings  # noqa: E402
from app.gemini_llm import GeminiLLM  # noqa: E402
from app.graphs.choose_designer import normalize_analysis  # noqa: E402
from app.llm import FakeLLM  # noqa: E402
from app.sanitize import sanitize_text  # noqa: E402
from app.validation import missing_fields  # noqa: E402
from evals.dataset import DATASET_NAME, EXAMPLES  # noqa: E402
from evals.evaluators import CODE_EVALUATORS, build_judges  # noqa: E402

PAUSE_SECONDS = 2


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


# מחזירה את הערך של דגל עם ערך (למשל --limit 5), או None.
def flag_value(name: str) -> str | None:
    if name in sys.argv:
        index = sys.argv.index(name)
        return sys.argv[index + 1] if index + 1 < len(sys.argv) else None
    return None


# בונה את פונקציית המטרה: מקבלת קלט של דוגמה, מריצה את הלוגיקה של הסוכן, ומחזירה את התוצאה להערכה.
def make_target(llm, errors: list | None = None, pause: float = PAUSE_SECONDS):
    # מריצה את הלוגיקה של הסוכן על קלט אחד.
    def run(inputs: dict) -> dict:
        time.sleep(pause)
        if inputs["flow"] == "post_job":
            text = sanitize_text(inputs["text"])  # כמו בשרת: הסתרת פרטי קשר לפני הכול
            fields = llm.extract_fields(text, {}, [])
            missing = missing_fields(fields)
            # כמו בסוכן: הטיוטה הראשונה היא תוצאת החילוץ (בלי קריאה נוספת למודל).
            draft = dict(fields) if not missing else None
            return {"fields": fields, "missing": missing, "draft": draft}
        proposals = inputs["proposals"]
        raw = llm.compare_proposals(inputs["job"], proposals)
        return {"analysis": normalize_analysis(raw, [p["id"] for p in proposals])}

    # עוטפת את ההרצה: כשל נרשם (עם הסיבה האמיתית) כדי לדווח עליו בסוף, ואז נזרק הלאה.
    def target(inputs: dict) -> dict:
        try:
            return run(inputs)
        except Exception as error:
            cause = error.__cause__ or error
            if errors is not None:
                errors.append(f"{type(cause).__name__}: {str(cause)[:200]}")
            raise

    return target


# מדפיסה סיכום: לכל evaluator, כמה דוגמאות נבדקו, הציון הממוצע, ומה נכשל (אם נתנו הערות).
def print_summary(scores: dict, failures: dict) -> None:
    print("\n===== סיכום לפי evaluator =====")
    for key in sorted(scores):
        values = scores[key]
        mean = sum(values) / len(values)
        print(f"{key}: ממוצע {mean:.2f} על {len(values)} דוגמאות")
        for note in failures.get(key, [])[:3]:
            print(f"    - {note}")


# הרצה מקומית: בלי LangSmith. מריצה כל דוגמה, כל evaluator, ומדפיסה סיכום.
def run_local(target, evaluators: list, examples: list[dict]) -> None:
    scores, failures = defaultdict(list), defaultdict(list)
    for number, example in enumerate(examples, start=1):
        print(f"... דוגמה {number}/{len(examples)} ({example['inputs']['flow']})", flush=True)
        try:
            outputs = target(example["inputs"])
        except Exception as error:
            print(f"    שגיאת הרצה: {type(error).__name__}: {str(error)[:150]}")
            continue
        for evaluator in evaluators:
            result = evaluator(inputs=example["inputs"], outputs=outputs, reference_outputs=example["outputs"])
            if result.get("score") is not None:
                scores[result["key"]].append(result["score"])
                if result["score"] < 1:
                    failures[result["key"]].append(f"דוגמה {number}: {result.get('comment', '')}"[:200])
    print_summary(scores, failures)


# הרצה מול LangSmith: יוצרת דאטהסט (אם עוד לא קיים), מריצה evaluate() עם tracing, ומדפיסה סיכום.
def run_langsmith(target, evaluators: list, limit: int | None, model_name: str) -> None:
    from langsmith import Client, evaluate

    if not os.environ.get("LANGSMITH_API_KEY"):
        print("LANGSMITH_API_KEY לא נמצא ב-agent\\.env. אפשר להריץ עם --local בלי LangSmith.")
        return
    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ.setdefault("LANGSMITH_PROJECT", "rega-grafi-agent")

    client = Client()
    if not client.has_dataset(dataset_name=DATASET_NAME):
        dataset = client.create_dataset(DATASET_NAME, description="הערכת הסוכן של רגע גרפי: זרימה 1 וזרימה 2")
        client.create_examples(dataset_id=dataset.id, examples=EXAMPLES)
        print(f"נוצר דאטהסט {DATASET_NAME} עם {len(EXAMPLES)} דוגמאות.")
    else:
        print(f"הדאטהסט {DATASET_NAME} כבר קיים, משתמשים בו.")

    data = list(client.list_examples(dataset_name=DATASET_NAME, limit=limit)) if limit else DATASET_NAME
    results = evaluate(
        target, data=data, evaluators=evaluators, experiment_prefix="rega-grafi",
        max_concurrency=1, metadata={"model": model_name}, client=client,
    )

    scores, failures = defaultdict(list), defaultdict(list)
    for row in results:
        for result in row["evaluation_results"]["results"]:
            if result.score is not None:
                scores[result.key].append(result.score)
                if result.score < 1:
                    failures[result.key].append((result.comment or "")[:200])
    print(f"\nהניסוי ב-LangSmith: {results.experiment_name}")
    print_summary(scores, failures)


# נקודת הכניסה: בוחרת מצב לפי הדגלים ומריצה.
def main() -> None:
    load_env_file()
    settings = load_settings()
    limit = int(flag_value("--limit") or 0) or None
    fake = "--fake" in sys.argv
    local = fake or "--local" in sys.argv
    model_name = flag_value("--model") or settings.llm_model

    if not fake and not os.environ.get("GOOGLE_API_KEY"):
        print("GOOGLE_API_KEY לא נמצא ב-agent\\.env. אפשר להריץ עם --fake בלי מפתח.")
        return
    if local:
        os.environ["LANGSMITH_TRACING"] = "false"

    llm = FakeLLM() if fake else GeminiLLM(model_name, max_retries=settings.llm_max_retries)
    evaluators = list(CODE_EVALUATORS) + ([] if fake else build_judges(llm))
    errors: list[str] = []
    pause = float(flag_value("--pause") or PAUSE_SECONDS)
    target = make_target(llm, errors, pause)
    print(f"מצב: {'fake' if fake else model_name} | {'מקומי' if local else 'LangSmith'} | {len(evaluators)} evaluators")

    if local:
        run_local(target, evaluators, EXAMPLES[:limit] if limit else EXAMPLES)
    else:
        run_langsmith(target, evaluators, limit, model_name)

    if errors:
        print(f"\nשימי לב: {len(errors)} דוגמאות נכשלו בהרצה ולא נספרו בציונים. הסיבות:")
        for reason in sorted(set(errors))[:3]:
            print(f"    - {reason}")
    else:
        print("\nכל הדוגמאות רצו בלי שגיאות.")


if __name__ == "__main__":
    main()
