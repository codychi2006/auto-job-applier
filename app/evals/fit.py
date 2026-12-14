"""Fit eval: score C's labeled jobs the way the app does (resume summary, batches of 10) and compare with C's calls."""
from .. import ai, db
from . import EvalError, calibrate, metrics, record


def run_fit(client=None) -> dict:
    resume = db.get_resume()
    if not resume:
        raise EvalError("No resume yet: upload your resume on the Resumes page first.")
    labeled = db.eval_labeled()
    if not labeled:
        raise EvalError("No rated jobs yet: open the Rate jobs page (Profile > Measuring Claude) and rate some jobs.")
    rec = record.Recorder(client or ai.get_client())
    summary = ai.make_summary(resume["text"], client=rec)
    interest = db.get_setting("interest", "") or ""
    rows = []
    for i in range(0, len(labeled), ai.SCORE_BATCH):
        chunk = labeled[i:i + ai.SCORE_BATCH]
        jobs = [db.get_job(r["job_id"]) for r in chunk]
        try:
            got, error = ai.score_batch(jobs, summary, client=rec, interest=interest), None
        except ai.AIStop as e:  # not signed in, usage limit: no point going on
            raise EvalError(str(e))
        except ai.AIError as e:
            got, error = {}, str(e) or type(e).__name__
        for r in chunk:
            item = got.get(r["job_id"])
            rows.append({"job_id": r["job_id"], "title": r["title"], "company": r["company"], "label": r["label"],
                         "score": item.score if item else None, "reason": item.reason if item else None,
                         "error": None if item else (error or "missing from Claude's answer")})
    instructions = ai.BATCH_INSTRUCTIONS + (ai.INTEREST_INSTRUCTIONS if interest.strip() else "")
    prompt = record.fingerprint(ai.SUMMARY_INSTRUCTIONS, instructions)
    cal = record.load_calibration()
    # Cutoffs fitted to another prompt's scores don't carry over: use the prompt's own bands until `calibrate`.
    skipped = bool(cal) and bool(cal.get("prompt")) and cal["prompt"] != prompt
    cuts = (int(cal["strong"]), int(cal["maybe"])) if cal and not skipped else metrics.PROMPT_CUTS
    return {"model": ai.score_model(), "backend": ai.backend_name() if client is None else "test",
            "prompt": prompt, "commit": record.git_commit(),
            "cutoffs": f"{cuts[0]}/{cuts[1]}", "calibration_skipped": skipped, "rows": rows,
            "metrics": metrics.fit_metrics(rows, cuts), "held_out": calibrate.held_out(rows, cal, cuts),
            "usage": rec.usage()}
