import re

import pytest

from app import ai
from app.ai_models import BatchItem, BatchScores, ResumeSummary
from tests.conftest import make_job
from tests.fakeai import FakeClient


def smart(score=60, drop=None, extra=None):
    def out(kw):
        if kw["output_format"] is ResumeSummary:
            return ResumeSummary(summary="Python dev, intern level")
        ids = [int(x) for x in re.findall(r"\[job (\d+)\]", kw["messages"][0]["content"])]
        items = [BatchItem(job_id=i, score=score, reason="ok", missing=[]) for i in ids if i != drop]
        if extra:
            items.append(BatchItem(job_id=extra, score=99, reason="?", missing=[]))
        return BatchScores(items=items)
    return out


def seed(db, n, prescores=None):
    for i in range(n):
        db.upsert_job(make_job(external_id=str(i), title=f"Job {i}", description=f"Requirements: thing {i}"))
    ids = [db.job_id_for("greenhouse:acme", str(i)) for i in range(n)]
    for i, jid in enumerate(ids):
        db.update_job(jid, pre_score=(prescores[i] if prescores else 50))
    db.add_resume("r.pdf", "/r", "resume text " * 30)
    return ids


def batch_calls(fake):
    return [c for c in fake.calls if c["output_format"] is BatchScores]


def test_excerpt_starts_at_requirements():
    d = "About us: we make widgets. " * 20 + "\nRequirements:\n- Python\n- SQL"
    assert ai.requirements_excerpt(d).startswith("Requirements")


def test_excerpt_trims():
    assert len(ai.requirements_excerpt("x" * 5000, limit=1500)) <= 1500


def test_excerpt_without_heading_uses_start():
    assert ai.requirements_excerpt("Build things with Go.") == "Build things with Go."


def test_batches_of_ten(tmp_db):
    ids = seed(tmp_db, 25)
    fake = FakeClient(default=smart())
    assert ai.score_new_jobs(ids, client=fake) == 25
    assert len(batch_calls(fake)) == 3


def test_cap_picks_highest_prescore(tmp_db):
    ids = seed(tmp_db, 5, prescores=[10, 90, 30, 80, 20])
    tmp_db.set_setting("score_cap", "2")
    fake = FakeClient(default=smart())
    ai.score_new_jobs(ids, client=fake)
    scored = {j["external_id"] for j in tmp_db.list_jobs() if j["fit_score"] is not None}
    assert scored == {"1", "3"}


def test_batch_ignores_unknown_and_missing_ids(tmp_db):
    ids = seed(tmp_db, 3)
    fake = FakeClient(default=smart(drop=ids[1], extra=9999))
    assert ai.score_new_jobs(ids, client=fake) == 2
    assert tmp_db.get_job(ids[1])["fit_score"] is None


def test_summary_cached_per_resume(tmp_db):
    ids = seed(tmp_db, 3)
    fake = FakeClient(default=smart())
    ai.score_new_jobs(ids[:1], client=fake)
    ai.score_new_jobs(ids[1:], client=fake)
    assert sum(1 for c in fake.calls if c["output_format"] is ResumeSummary) == 1


def test_new_default_resume_rescores(tmp_db):
    ids = seed(tmp_db, 2)
    fake = FakeClient(default=smart())
    ai.score_new_jobs(ids, client=fake)
    r2 = tmp_db.add_resume("r2.pdf", "/r2", "other resume " * 30)
    tmp_db.set_default_resume(r2)
    assert ai.score_new_jobs(ids, client=fake) == 2
    assert sum(1 for c in fake.calls if c["output_format"] is ResumeSummary) == 2


def test_batch_prompt_is_trimmed(tmp_db):
    tmp_db.upsert_job(make_job(external_id="big", description="Intro. " * 2000 + "Requirements: Python"))
    jid = tmp_db.job_id_for("greenhouse:acme", "big")
    tmp_db.add_resume("r.pdf", "/r", "resume text " * 30)
    fake = FakeClient(default=smart())
    ai.score_new_jobs([jid], client=fake)
    content = batch_calls(fake)[0]["messages"][0]["content"]
    assert len(content) < 2500 and "Requirements: Python" in content
    assert "resume text resume text" not in str(batch_calls(fake)[0]["system"])


def test_batch_error_skips_chunk_and_continues(tmp_db):
    ids = seed(tmp_db, 20)
    state = {"n": 0}
    good = smart()

    def flaky(kw):
        if kw["output_format"] is BatchScores:
            state["n"] += 1
            if state["n"] == 1:
                raise ai.AIError("overloaded")
        return good(kw)
    fake = FakeClient(default=flaky)
    with pytest.raises(ai.AIError, match=r"Scored 10 jobs; 10 skipped.*overloaded"):
        ai.score_new_jobs(ids, client=fake)
    assert sum(1 for i in ids if tmp_db.get_job(i)["fit_score"] is not None) == 10


def test_single_failed_chunk_with_cached_summary_is_reported(tmp_db):
    ids = seed(tmp_db, 3)
    ai.resume_summary(tmp_db.get_resume(), client=FakeClient(default=smart()))

    def limit(kw):
        raise ai.AIError("You've hit your Claude plan's usage limit.")
    with pytest.raises(ai.AIError, match="usage limit"):
        ai.score_new_jobs(ids, client=FakeClient(default=limit))


def test_stop_error_ends_scoring_at_once(tmp_db):
    ids = seed(tmp_db, 40)
    ai.resume_summary(tmp_db.get_resume(), client=FakeClient(default=smart()))
    fake = FakeClient(default=lambda kw: (_ for _ in ()).throw(ai.AIStop("not signed in")))
    with pytest.raises(ai.AIError, match="not signed in"):
        ai.score_new_jobs(ids, client=fake)
    assert len(fake.calls) == 1


def test_cap_zero_means_no_scoring(tmp_db):
    ids = seed(tmp_db, 3)
    tmp_db.set_setting("score_cap", "0")
    fake = FakeClient(default=smart())
    assert ai.score_new_jobs(ids, client=fake) == 0
    assert fake.calls == []


def test_three_failed_chunks_raise(tmp_db):
    ids = seed(tmp_db, 40)

    def bad(kw):
        if kw["output_format"] is BatchScores:
            raise ai.AIError("limit")
        return smart()(kw)
    with pytest.raises(ai.AIError, match="stopped"):
        ai.score_new_jobs(ids, client=FakeClient(default=bad))


def test_skips_already_scored_for_same_resume(tmp_db):
    ids = seed(tmp_db, 3)
    fake = FakeClient(default=smart())
    ai.score_new_jobs(ids, client=fake)
    assert ai.score_new_jobs(ids, client=fake) == 0
    assert len(batch_calls(fake)) == 1


def test_cap_default_fifty(tmp_db):
    ids = seed(tmp_db, 60)
    assert ai.score_new_jobs(ids, client=FakeClient(default=smart())) == 50
