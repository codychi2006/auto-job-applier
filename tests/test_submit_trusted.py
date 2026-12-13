"""Submit, but only trusted jobs: every page went on by itself and nothing was worked out new this time."""
from app import answers, db as _db, runner
from app.filler import Field
from tests.conftest import make_job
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


# ---- the site asks to verify your email after Submit: the app reads Gmail and finishes it ----
import time  # noqa: E402

import pytest  # noqa: E402

from app import mailcodes  # noqa: E402


class Verifying(Submitting):
    def __init__(self, steps, result, after="submitted", **kw):
        super().__init__(steps, result=result, **kw)
        self.after, self.codes, self.links = after, [], []

    def submit_code(self, job_id, code):
        self.codes.append(code)
        return self.after

    def confirm_link(self, job_id, url):
        self.links.append(url)
        return self.after


@pytest.fixture
def gmail(tmp_db):
    tmp_db.set_setting("gmail_address", "me@gmail.com")
    tmp_db.set_setting("gmail_app_password", "abcd efgh ijkl mnop")
    return tmp_db


def _mail(monkeypatch, found):
    calls = []

    def fake(host, since, want="code", **kw):
        calls.append((host, since, want))
        return found
    monkeypatch.setattr(mailcodes, "fetch", fake)
    return calls


def test_code_after_submit_is_read_from_email_and_entered(gmail, monkeypatch):
    _known()
    calls = _mail(monkeypatch, mailcodes.Found("482913", None, "x.com"))
    fake = Verifying([("next", [NAME]), ("final", [])], result="verify_code", fields=[NAME])
    before = time.time()
    jid, run = _go(gmail, fake)
    assert fake.submitted == [jid] and fake.codes == ["482913"]
    assert calls and calls[0][2] == "code" and before - 1 <= calls[0][1] <= time.time()
    job = gmail.get_job(jid)
    assert job["status"] == "applied" and run.slot(jid).note == runner.SUBMITTED_VERIFIED


def test_link_after_submit_is_opened(gmail, monkeypatch):
    _known()
    _mail(monkeypatch, mailcodes.Found(None, "https://x.com/confirm?t=1", "x.com"))
    fake = Verifying([("final", [])], result="verify_link", fields=[NAME])
    jid, run = _go(gmail, fake)
    assert fake.links == ["https://x.com/confirm?t=1"] and gmail.get_job(jid)["status"] == "applied"
    assert run.slot(jid).note == runner.SUBMITTED_VERIFIED


def test_code_after_submit_without_email_setup_asks_you(tmp_db, monkeypatch):
    _known()
    calls = _mail(monkeypatch, mailcodes.Found("482913", None, "x.com"))
    fake = Verifying([("final", [])], result="verify_code", fields=[NAME])
    jid, run = _go(tmp_db, fake)
    assert calls == [] and fake.codes == []
    assert tmp_db.get_job(jid)["status"] != "applied" and run.slot(jid).note == runner.VERIFY_AFTER_SUBMIT


def test_code_after_submit_not_in_email_asks_you(gmail, monkeypatch):
    _known()
    _mail(monkeypatch, None)
    fake = Verifying([("final", [])], result="verify_code", fields=[NAME])
    jid, run = _go(gmail, fake)
    assert fake.codes == [] and gmail.get_job(jid)["status"] != "applied"
    assert run.slot(jid).note == runner.NO_EMAIL_CODE_AFTER_SUBMIT


def test_code_after_submit_not_accepted_says_so(gmail, monkeypatch):
    _known()
    _mail(monkeypatch, mailcodes.Found("482913", None, "x.com"))
    fake = Verifying([("final", [])], result="verify_code", after="unconfirmed", fields=[NAME])
    jid, run = _go(gmail, fake)
    assert fake.codes == ["482913"] and gmail.get_job(jid)["status"] != "applied"
    assert run.slot(jid).note == runner.VERIFY_UNCONFIRMED


def test_gmail_refusal_after_submit_is_shown_masked(gmail, monkeypatch):
    _known()

    def boom(*a, **k):
        raise mailcodes.MailError("Gmail said: AUTHENTICATIONFAILED for ****")
    monkeypatch.setattr(mailcodes, "fetch", boom)
    fake = Verifying([("final", [])], result="verify_code", fields=[NAME])
    jid, run = _go(gmail, fake)
    note = run.slot(jid).note
    assert note == runner.VERIFY_EMAIL_TROUBLE.format("Gmail said: AUTHENTICATIONFAILED for ****")
    assert "abcd" not in note and fake.codes == []


def test_daily_cap_holds_submit(tmp_db):
    _known()
    tmp_db.set_setting("daily_cap", "1")
    tmp_db.upsert_job(make_job(external_id="done-today"))
    done = [j for j in tmp_db.list_jobs() if j["external_id"] == "done-today"][0]["id"]
    tmp_db.update_job(done, status="applied", applied_at=tmp_db.now())
    fake = Submitting([("final", [])], fields=[NAME])
    jid, run = _go(tmp_db, fake)
    assert fake.submitted == [] and runner.CAP_REACHED in run.slot(jid).note
