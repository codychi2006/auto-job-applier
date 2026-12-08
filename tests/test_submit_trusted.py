"""Submit, but only trusted jobs: every page went on by itself and nothing was worked out new this time."""
from app import answers, db as _db, runner
from app.filler import Field
from tests.test_multipage import Pages
from tests.test_runner import make_run, seed, states, wait_for

NAME = Field("#n", "Preferred pronouns", "text", required=True)


class Submitting(Pages):
    def __init__(self, steps, result="submitted", **kw):
        super().__init__(steps, **kw)
        self.result, self.submitted = result, []

    def submit(self, job_id):
        self.submitted.append(job_id)
        return self.result


def _known():
    answers.record(NAME.label, "text", "they/them", "new", None)


def _go(tmp_db, fake, **kw):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, fake, **kw)
    wait_for(lambda: states(run).get(ids[0]) == "done")
    return ids[0], run


def test_trusted_job_is_submitted_and_marked_applied(tmp_db):
    _known()
    fake = Submitting([("next", [NAME]), ("final", [])], fields=[NAME])
    jid, run = _go(tmp_db, fake)
    assert fake.submitted == [jid]
    job = tmp_db.get_job(jid)
    assert job["status"] == "applied" and job["applied_at"]
    assert run.slot(jid).note == runner.SUBMITTED


def test_page_that_stopped_for_review_is_not_submitted(tmp_db):
    ids = seed(tmp_db, 1)
    fake = Submitting([("final", [])], fields=[NAME])
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.save_review(ids[0], {f"a_{ids[0]}_0": "they/them"})
    wait_for(lambda: states(run).get(ids[0]) == "done")
    assert fake.submitted == [] and run.slot(ids[0]).note.startswith(runner.FINAL_PAGE)


def test_novel_slot_not_submitted(tmp_db):
    _known()
    fake = Submitting([("final", [])], fields=[NAME])
    ids = seed(tmp_db, 1)
    orig = runner.Run._plan

    def plan_and_mark(self, slot, fields, force=False):
        slot.novel.append("read an odd label")
        return orig(self, slot, fields, force)
    runner.Run._plan = plan_and_mark
    try:
        run = make_run(tmp_db, ids, 1, fake)
        wait_for(lambda: states(run).get(ids[0]) == "done")
    finally:
        runner.Run._plan = orig
    assert fake.submitted == [] and "read an odd label" in run.slot(ids[0]).note


def test_switched_off_not_submitted(tmp_db):
    _known()
    tmp_db.set_setting("auto_submit", "0")
    fake = Submitting([("final", [])], fields=[NAME])
    jid, run = _go(tmp_db, fake)
    assert fake.submitted == []


def test_unconfirmed_submit_says_so(tmp_db):
    _known()
    fake = Submitting([("final", [])], result="unconfirmed", fields=[NAME])
    jid, run = _go(tmp_db, fake)
    assert fake.submitted == [jid] and run.slot(jid).note == runner.SUBMIT_UNCONFIRMED
    assert tmp_db.get_job(jid)["status"] != "applied"


def test_one_page_form_without_final_page_not_submitted(tmp_db):
    _known()
    fake = Submitting([("none", [])], fields=[NAME])
    jid, run = _go(tmp_db, fake)
    assert fake.submitted == []
