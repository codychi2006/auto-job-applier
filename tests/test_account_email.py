"""Creating an account at Apply time: the site asks to verify the email (a code or a link) before the form shows.
The app reads it from Gmail and carries on to the form."""
import time

import pytest

from app import filler, mailcodes, runner
from app.filler import Field
from tests.test_runner import COLOR, FakeSession, make_run, seed, states, wait_for
from tests.test_unknown_pages import FORMS, _open, session  # noqa: F401

CODE_BOX = Field("#c", "Verification code", "text")
FIRST = Field("#fn", "First name", "text")


class Verify(FakeSession):
    """open_job lands on "verify your email" (after the app made the account); finishing it shows the form."""
    def __init__(self, step, first=(), after=None):
        super().__init__(fields=[COLOR])
        self.step, self.first, self.after = step, list(first), after
        self.steps_asked, self.codes, self.links = 0, [], []

    def open_job(self, job):
        self.opened.append(job["external_id"])
        return list(self.first)

    def snapshot_page(self, job_id):
        return {"host": "jobs.x.com", "headings": [], "buttons": [], "inputs": []}

    def email_step(self, job_id):
        self.steps_asked += 1
        return self.step

    def finish_email_step(self, job, code=None, link=None):
        (self.codes if code else self.links).append(code or link)
        return list(self.fields) if self.after is None else self.after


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


def _go(db, fake, until=("ready",)):
    ids = seed(db, 1)
    run = make_run(db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) in until + ("error", "manual", "done"))
    return ids[0], run


def test_code_after_creating_account_is_entered_then_form_prepared(gmail, monkeypatch):
    calls = _mail(monkeypatch, mailcodes.Found("482913", None, "x.com"))
    fake = Verify("code", first=[CODE_BOX])
    start = time.time()
    jid, run = _go(gmail, fake)
    assert fake.codes == ["482913"] and states(run)[jid] == "ready"
    assert calls[0][2] == "code" and start - 1 <= calls[0][1] <= time.time()
    assert [q.field.label for q in run.slot(jid).plan.questions] == [COLOR.label]  # never the code box


def test_link_after_creating_account_is_opened(gmail, monkeypatch):
    gmail.save_site_account("jobs.x.com", "me@gmail.com", "Pw1!", None)
    _mail(monkeypatch, mailcodes.Found(None, "https://x.com/activate/1", "x.com"))
    fake = Verify("link")
    jid, run = _go(gmail, fake)
    assert fake.links == ["https://x.com/activate/1"] and states(run)[jid] == "ready"


def test_check_your_email_on_a_site_without_an_account_is_left_alone(gmail, monkeypatch):
    calls = _mail(monkeypatch, mailcodes.Found(None, "https://x.com/activate/1", "x.com"))
    fake = Verify("link")
    jid, run = _go(gmail, fake)
    assert calls == [] and fake.links == []


def test_without_email_setup_asks_you(tmp_db, monkeypatch):
    calls = _mail(monkeypatch, mailcodes.Found("482913", None, "x.com"))
    fake = Verify("code", first=[CODE_BOX])
    jid, run = _go(tmp_db, fake)
    assert calls == [] and fake.codes == []
    assert run.slot(jid).error == runner.VERIFY_ACCOUNT


def test_code_not_in_email_asks_you(gmail, monkeypatch):
    _mail(monkeypatch, None)
    fake = Verify("code", first=[CODE_BOX])
    jid, run = _go(gmail, fake)
    assert fake.codes == [] and run.slot(jid).error == runner.NO_EMAIL_CODE


def test_still_no_form_after_the_code_asks_you(gmail, monkeypatch):
    _mail(monkeypatch, mailcodes.Found("482913", None, "x.com"))
    fake = Verify("code", first=[CODE_BOX], after=[])
    jid, run = _go(gmail, fake)
    assert fake.codes == ["482913"] and run.slot(jid).error == runner.VERIFY_ACCOUNT


def test_application_form_is_not_checked(gmail, monkeypatch):
    calls = _mail(monkeypatch, None)
    fake = Verify("code", first=[FIRST, COLOR])
    jid, run = _go(gmail, fake)
    assert fake.steps_asked == 0 and calls == [] and states(run)[jid] == "ready"


# ---- the browser ----
def test_browser_spots_code_and_link_steps(session):
    _open(session, "account_verify_code.html")
    assert session.email_step(1) == "code"
    _open(session, "verify_wait.html")
    assert session.email_step(1) == "link"
    _open(session, "verified.html")
    assert session.email_step(1) is None


def test_browser_enters_code_and_reads_the_form(session):
    _open(session, "account_verify_code.html")
    fields = session.finish_email_step({"id": 1}, code="482913")
    assert [f.label for f in fields] == ["First name"]


def test_browser_opens_link_and_reads_the_form(session):
    _open(session, "verify_wait.html")
    fields = session.finish_email_step({"id": 1}, link=(FORMS / "verified.html").as_uri())
    assert [f.label for f in fields] == ["Why do you want to work here?"]
