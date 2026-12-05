import pytest

from app import ai
from app.ai_models import FitScore, ResumeFeedback
from tests.conftest import make_job
from tests.fakeai import FakeClient


def _seed(db, n):
    for i in range(n):
        db.upsert_job(make_job(external_id=str(i), title=f"Engineer {i}"))
    return [r["id"] for r in db.list_jobs()]


def test_score_new_jobs_respects_cap(tmp_db):
    ids = _seed(tmp_db, 60)
    tmp_db.add_resume("r.pdf", "/r.pdf", "resume text")
    fake = FakeClient(default=FitScore(score=70, reason="ok", missing=[]))
    assert ai.score_new_jobs(ids, client=fake) == 50
    assert len(fake.calls) == 50


def test_score_cap_setting(tmp_db):
    ids = _seed(tmp_db, 10)
    tmp_db.add_resume("r.pdf", "/r.pdf", "resume text")
    tmp_db.set_setting("score_cap", "3")
    fake = FakeClient(default=FitScore(score=70, reason="ok", missing=[]))
    assert ai.score_new_jobs(ids, client=fake) == 3


def test_score_skips_already_scored_for_same_resume(tmp_db):
    ids = _seed(tmp_db, 2)
    tmp_db.add_resume("r.pdf", "/r.pdf", "resume text")
    fake = FakeClient(default=FitScore(score=80, reason="good", missing=["Go"]))
    ai.score_new_jobs(ids, client=fake)
    assert ai.score_new_jobs(ids, client=fake) == 0
    job = tmp_db.get_job(ids[0])
    assert job["fit_score"] == 80 and "good" in job["fit_summary"] and "Go" in job["fit_summary"]


def test_score_without_resume_scores_nothing(tmp_db):
    ids = _seed(tmp_db, 2)
    assert ai.score_new_jobs(ids, client=FakeClient()) == 0


def test_refusal_raises(tmp_db):
    fake = FakeClient(stop_reason="refusal")
    with pytest.raises(ai.AIRefused):
        ai.score_fit({"title": "x", "company": "y", "location": "", "description": ""}, "resume", client=fake)


def test_request_uses_model_thinking_and_fallbacks(tmp_db):
    fake = FakeClient(default=FitScore(score=1, reason="", missing=[]))
    ai.score_fit({"title": "x", "company": "y", "location": "", "description": ""}, "resume", client=fake)
    kw = fake.calls[0]
    assert kw["model"] == "claude-sonnet-5-5"  # scoring uses the score_model setting
    assert kw["thinking"] == {"type": "adaptive"}
    assert kw["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in kw["betas"]
    assert kw["output_format"] is FitScore


def test_feedback_prompt_includes_library_ids(tmp_db):
    lib = [{"id": 7, "kind": "project", "title": "Campus Rideshare App", "org": "Hackathon", "start": "2025",
            "end": "2025", "bullets": "Built with Flutter", "skills": "Flutter", "on_resume": 0}]
    fake = FakeClient(default=ResumeFeedback(summary="", cut=[], replace=[], add=[], grow=[]))
    ai.resume_feedback(None, "resume", lib, client=fake)
    text = str(fake.calls[0]["messages"]) + str(fake.calls[0]["system"])
    assert "[id 7]" in text and "Campus Rideshare App" in text
    assert "only" in str(fake.calls[0]["system"]).lower()


@pytest.mark.parametrize("label,ftype,expected", [
    ("Are you authorized to work in the US?", "select", "short"),
    ("Years of experience", "number", "short"),
    ("Why do you want to work here?", "textarea", "writing"),
    ("Tell us about a project you're proud of", "text", "writing"),
    ("Pronouns", "text", "short"),
])
def test_classify_rules(label, ftype, expected):
    fake = FakeClient()
    assert ai.classify_question(label, ftype, client=fake) == expected
    assert fake.calls == []


def test_classify_ambiguous_textarea_asks_claude(tmp_db):
    from app.ai_models import QuestionKind
    fake = FakeClient(default=QuestionKind(kind="short"))
    assert ai.classify_question("Current employer", "textarea", client=fake) == "short"
    assert len(fake.calls) == 1


def test_match_question_returns_id(tmp_db):
    from app.ai_models import QuestionMatch
    fake = FakeClient(default=QuestionMatch(match_id=3))
    cands = [{"id": 3, "text": "Are you legally authorized to work in the US?"}]
    assert ai.match_question("Authorized to work in United States?", cands, client=fake) == 3


def test_match_question_rejects_unknown_id(tmp_db):
    from app.ai_models import QuestionMatch
    fake = FakeClient(default=QuestionMatch(match_id=99))
    assert ai.match_question("x", [{"id": 3, "text": "y"}], client=fake) is None


def test_match_question_no_candidates_skips_call():
    fake = FakeClient()
    assert ai.match_question("x", [], client=fake) is None and fake.calls == []
