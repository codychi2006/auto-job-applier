"""Writing eval: Claude's A-F grade ("Grade it") on pieces C graded blind, compared with C's grade.

Claude grading writing is an LLM-as-judge; this checks the judge against C, including which way it leans."""
from .. import ai, db
from . import EvalError, record
from .metrics import spearman

GRADES = ("A", "B", "C", "D", "F")
POINTS = {"A": 4, "B": 3, "C": 2, "D": 1, "F": 0}


def writing_metrics(rows: list[dict]) -> dict:
    graded = [r for r in rows if r.get("grade")]
    gaps = [POINTS[r["grade"]] - POINTS[r["label"]] for r in graded]  # Claude minus C: negative = Claude stricter
    grid = {you: {g: 0 for g in GRADES} for you in GRADES}
    for r in graded:
        grid[r["label"]][r["grade"]] += 1
    n = len(graded)
    return {"n": len(rows), "graded": n, "failures": len(rows) - n,
            "exact": sum(1 for g in gaps if g == 0) / n if n else None,
            "within_one": sum(1 for g in gaps if abs(g) <= 1) / n if n else None,
            "spearman": spearman([POINTS[r["label"]] for r in graded], [POINTS[r["grade"]] for r in graded]),
            "mean_gap": round(sum(gaps) / n, 2) if n else None,
            "stricter": sum(1 for g in gaps if g < 0), "same": sum(1 for g in gaps if g == 0),
            "looser": sum(1 for g in gaps if g > 0), "grid": grid,
            **_target_metrics(graded)}


def _target_metrics(graded: list[dict]) -> dict:
    """For practice pieces written on purpose at a level: how often Claude and C land on that level."""
    t = [r for r in graded if r.get("target")]
    return {"with_target": len(t),
            "claude_hits_target": sum(1 for r in t if r["grade"] == r["target"]) / len(t) if t else None,
            "you_hit_target": sum(1 for r in t if r["label"] == r["target"]) / len(t) if t else None}


def run_writing(client=None) -> dict:
    labeled = db.eval_writing_labeled()
    if not labeled:
        raise EvalError("No graded writing yet: open the Rate writing page (Profile > Measuring Claude) and grade "
                        "some pieces.")
    rec = record.Recorder(client or ai.get_client())
    rows = []
    for p in labeled:
        job = db.get_job(p["job_id"]) if p["job_id"] else None
        job = job or {"title": p["title"] or "", "company": p["company"] or "", "location": "", "description": ""}
        try:
            out, error = ai.grade_answer(p["question"], p["text"], job, client=rec), None
        except ai.AIStop as e:  # not signed in, usage limit: no point going on
            raise EvalError(str(e))
        except ai.AIError as e:
            out, error = None, str(e) or type(e).__name__
        rows.append({"id": p["id"], "kind": p["kind"], "question": p["question"], "title": p["title"],
                     "company": p["company"], "label": p["label"], "target": p["target"], "grade": out.grade if out else None,
                     "fixes": out.fixes if out else [], "error": error})
    return {"model": ai.writing_model(), "backend": ai.backend_name() if client is None else "test",
            "prompt": record.fingerprint(ai.GRADE_INSTRUCTIONS), "commit": record.git_commit(),
            "rows": rows, "metrics": writing_metrics(rows), "usage": rec.usage()}
