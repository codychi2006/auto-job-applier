"""The fit eval scores C's labeled jobs the way the app does and compares with C's calls."""
import re

import pytest

from app import ai
from app.ai_models import BatchItem, BatchScores, ResumeSummary
from app.evals import fit
from tests.conftest import make_job
from tests.fakeai import FakeClient


def seed(db, n, labels=None):
    ids = []
    for i in range(n):
        db.upsert_job(make_job(external_id=str(i), title=f"Job {i}", description=f"Requirements: thing {i}"))
        ids.append(db.job_id_for("greenhouse:acme", str(i)))
    db.pick_eval_jobs(n)
    for i, jid in enumerate(ids):
        db.set_eval_label(jid, (labels or ["strong", "maybe", "poor"])[i % 3])
    return ids


def scorer(score_for, fail_batch=None):
    state = {"batch": 0}

    def out(kw):
        if kw["output_format"] is ResumeSummary:
            return ResumeSummary(summary="Python dev, intern level")
        state["batch"] += 1
        if state["batch"] == fail_batch:
            return None  # unreadable answer -> AIError
        ids = [int(x) for x in re.findall(r"\[job (\d+)\]", kw["messages"][0]["content"])]
        return BatchScores(items=[BatchItem(job_id=i, score=score_for(i), reason="ok", missing=[]) for i in ids])
    return out


def test_scores_labeled_jobs_in_batches(tmp_db):
    seed(tmp_db, 12)
    tmp_db.add_resume("r.pdf", "/r", "resume text " * 30)
    fake = FakeClient(default=scorer(lambda i: 90))
    run = fit.run_fit(client=fake)
    kinds = [c["output_format"] for c in fake.calls]
    assert kinds.count(ResumeSummary) == 1 and kinds.count(BatchScores) == 2
    assert all(c["model"] == ai.score_model() for c in fake.calls)
    assert len(run["rows"]) == 12 and all(r["score"] == 90 for r in run["rows"])
    assert run["metrics"]["n"] == 12 and abs(run["metrics"]["agreement"] - 4 / 12) < 1e-9
    assert run["model"] == ai.score_model() and len(run["prompt"]) == 12 and run["usage"]["calls"] == 3
    # the eval makes a fresh summary and doesn't replace the app's cached one
    assert tmp_db.latest_feedback_for_resume("resume_summary", tmp_db.get_resume()["id"]) is None


def test_failed_batch_counts_as_failures_and_run_goes_on(tmp_db):
    seed(tmp_db, 12)
    tmp_db.add_resume("r.pdf", "/r", "resume text " * 30)
    run = fit.run_fit(client=FakeClient(default=scorer(lambda i: 50, fail_batch=1)))
    m = run["metrics"]
    assert m["failures"] == 10 and m["scored"] == 2
    assert all(r["error"] for r in run["rows"][:10])


def test_job_missing_from_a_batch_is_a_failure(tmp_db):
    seed(tmp_db, 3)
    tmp_db.add_resume("r.pdf", "/r", "resume text " * 30)

    def out(kw):
        if kw["output_format"] is ResumeSummary:
            return ResumeSummary(summary="s")
        return BatchScores(items=[])
    run = fit.run_fit(client=FakeClient(default=out))
    assert run["metrics"]["failures"] == 3


def test_needs_labels_and_resume(tmp_db):
    with pytest.raises(fit.EvalError, match="resume"):
        fit.run_fit(client=FakeClient())
    tmp_db.add_resume("r.pdf", "/r", "resume text " * 30)
    with pytest.raises(fit.EvalError, match="Rate jobs"):
        fit.run_fit(client=FakeClient())


def test_uses_saved_cutoffs_and_reports_jobs_rated_after(tmp_db):
    from app.evals import record
    ids = seed(tmp_db, 6)
    tmp_db.add_resume("r.pdf", "/r", "resume text " * 30)
    from app.evals import record as rec
    prompt = rec.fingerprint(ai.SUMMARY_INSTRUCTIONS, ai.BATCH_INSTRUCTIONS)
    record.save_calibration({"strong": 60, "maybe": 30, "job_ids": ids[:3], "prompt": prompt})
    run = fit.run_fit(client=FakeClient(default=scorer(lambda i: 65)))
    assert run["metrics"]["cutoffs"] == {"strong": 60, "maybe": 30} and run["cutoffs"] == "60/30"
    assert run["metrics"]["confusion"]["strong"]["strong"] == 2  # 65 is strong under 60 / 30, maybe under 75 / 40
    assert run["held_out"]["n"] == 3


def test_cutoffs_from_another_prompt_are_not_used(tmp_db):
    """Cutoffs fitted to an older prompt's scores mean nothing for a new prompt: the prompt's own bands are used,
    and jobs rated since that calibration are still reported apart."""
    from app.evals import record
    ids = seed(tmp_db, 6)
    tmp_db.add_resume("r.pdf", "/r", "resume text " * 30)
    record.save_calibration({"strong": 50, "maybe": 44, "job_ids": ids[:3], "prompt": "old"})
    run = fit.run_fit(client=FakeClient(default=scorer(lambda i: 65)))
    assert run["metrics"]["cutoffs"] == {"strong": 75, "maybe": 40} and run["cutoffs"] == "75/40"
    assert run["calibration_skipped"] is True
    assert run["held_out"]["n"] == 3


def test_rubric_bands_judge_field_not_logistics():
    t = ai.SCORE_INSTRUCTIONS
    assert "75-100" in t and "40-74" in t and "0-39" in t
    assert "adjacent" in t and "Eligibility:" in t
    assert "decide the band first" in t.lower()
