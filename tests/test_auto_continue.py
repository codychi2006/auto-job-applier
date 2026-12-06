"""Pages whose required questions all have trusted answers are saved and continued without a Review stop."""
from app import answers, runner
from app.filler import Field
from tests.test_multipage import Pages
from tests.test_runner import make_run, seed, states, wait_for

NAME = Field("#n", "Preferred pronouns", "text", required=True)
WHY = Field("#w", "Why do you want to work here?", "textarea", required=True)
HEAR = Field("#h", "Where did you first see this role", "text")


def trust(label, ftype="text", answer="they/them", times=3):
    qid = answers.record(label, ftype, answer, "new", None)
    for _ in range(times):
        answers.record(label, ftype, answer, "confirmed", None, qid)


class Problems(Pages):
    def prefill_job(self, job_id, plan, values, resume_path):
        super().prefill_job(job_id, plan, values, resume_path)
        return ["Couldn't pick an answer for Country."]


def test_trusted_page_moves_on_without_review(tmp_db):
    trust(NAME.label)
    ids = seed(tmp_db, 1)
    fake = Pages([("next", [WHY]), ("final", [])], fields=[NAME])
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready" and run.slot(ids[0]).page == 2)
    assert run.slot(ids[0]).auto_pages == [1]
    assert len(fake.filled) == 1


def test_required_unconfirmed_answer_stops(tmp_db):
    trust(NAME.label, times=1)
    ids = seed(tmp_db, 1)
    fake = Pages([("final", [])], fields=[NAME])
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    import time; time.sleep(0.2)
    assert states(run)[ids[0]] == "ready" and run.slot(ids[0]).page == 1 and fake.filled == []


def test_required_writing_question_stops(tmp_db):
    answers.record(WHY.label, "textarea", "I like the mission", "new", None)
    ids = seed(tmp_db, 1)
    fake = Pages([("final", [])], fields=[WHY])
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    import time; time.sleep(0.2)
    assert states(run)[ids[0]] == "ready" and run.slot(ids[0]).auto_pages == []


def test_optional_guess_cleared_then_moves_on(tmp_db):
    trust(NAME.label)
    answers.record(HEAR.label, "text", "LinkedIn", "new", None)
    ids = seed(tmp_db, 1)
    fake = Pages([("final", [])], fields=[NAME, HEAR])
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "done")
    assert fake.cleared == [(ids[0], ["#h"])]


def test_prefill_problem_stops(tmp_db):
    trust(NAME.label)
    ids = seed(tmp_db, 1)
    fake = Problems([("final", [])], fields=[NAME])
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    import time; time.sleep(0.2)
    assert states(run)[ids[0]] == "ready" and run.slot(ids[0]).problems


def test_all_pages_trusted_ends_at_final(tmp_db):
    trust(NAME.label)
    ids = seed(tmp_db, 1)
    fake = Pages([("next", [NAME]), ("final", [])], fields=[NAME])
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "done")
    assert run.slot(ids[0]).note == runner.FINAL_PAGE and run.slot(ids[0]).auto_pages == [1, 2]


def test_review_page_lists_auto_pages(tmp_db):
    from fastapi.testclient import TestClient
    from app.main import app
    trust(NAME.label)
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, Pages([("next", [NAME]), ("next", [WHY])], fields=[NAME]))
    wait_for(lambda: states(run).get(ids[0]) == "ready" and run.slot(ids[0]).page == 3)
    text = TestClient(app).get(f"/review/{ids[0]}").text
    assert "Pages 1 and 2 were filled and saved automatically" in text


class WithSections(Pages):
    def prefill_job(self, job_id, plan, values, resume_path, sections=None):
        from app.sections import SectionReport
        super().prefill_job(job_id, plan, values, resume_path)
        return [], SectionReport(kinds=["education"], filled=["Stony Brook University"])


def test_education_and_work_page_waits_for_review(tmp_db):
    trust(NAME.label)
    ids = seed(tmp_db, 1)
    fake = WithSections([("final", [])], fields=[NAME])
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    import time; time.sleep(0.2)
    assert states(run)[ids[0]] == "ready" and run.slot(ids[0]).auto_pages == []
