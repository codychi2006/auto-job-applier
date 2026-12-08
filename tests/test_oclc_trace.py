"""Built from C's page log of a stuck OCLC run (Workday): the sign-in choice page was read as a question page with
a "Choose one" list and a privacy button, its remembered rule was "sign in", and signing in on a page with no
password box did nothing yet counted as moving on, so the same page was prepared as pages 2, 3, 4 ... ."""
import pytest

from app import filler, runner
from app.ai_models import PageVerdict
from app.filler import Field
from tests.test_runner import FakeSession, make_run, seed, states, wait_for

CHOOSE = Field("#choose", "Choose one", "listbox")
PRIVACY = Field("#priv", "I confirm that I have read and understood the Privacy Statement.", "buttons")
HOST = "oclc.wd1.myworkdayjobs.com"
CHOICE = {"host": HOST, "path": "/en-US/OCLC_Careers/job/x/apply/autofillWithResume", "title": "OCLC",
          "headings": ["Software Engineer Summer Intern"],
          "buttons": ["Skip to main content", "English", "Sign In", "Search for Jobs", "Introduce Yourself",
                      "main menu", "Back to Job Posting", "Privacy Statement", "Sign in with Apple",
                      "Sign in with Google", "Sign in with email", "X", "LinkedIn", "Facebook"],
          "inputs": [], "text": "Sign in"}
FP = filler.page_fingerprint(CHOICE)


class Choice(FakeSession):
    """The tab stays on the choice page whatever the app does (like the real sign_in there: no password box)."""
    def __init__(self, **kw):
        super().__init__(fields=[CHOOSE, PRIVACY], **kw)
        self.acts, self.plans = [], 0

    def snapshot_page(self, job_id):
        return dict(CHOICE)

    def next_page(self, job_id):
        return "unknown", []

    def act_on_page(self, job_id, action, button=None, fills=(), on_create=None):
        self.acts.append((action, button))
        return "next", [CHOOSE, PRIVACY]


@pytest.fixture
def no_claude(monkeypatch):
    calls = []

    def fake(snap, keys=()):
        calls.append(snap)
        return PageVerdict(kind="sign_in", action="sign_in", note="Sign-in choice page")
    monkeypatch.setattr(runner, "classify_page", fake)
    monkeypatch.setattr(filler, "known_passwords", lambda host: ["pw"])
    return calls


def _go(tmp_db, fake):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, fake)
    jid = ids[0]
    wait_for(lambda: states(run).get(jid) == "error")
    return jid, run


def test_remembered_sign_in_on_a_page_without_a_password_box_is_not_used_and_forgotten(tmp_db, no_claude):
    tmp_db.save_page_pattern(HOST, FP, "sign_in", "sign_in", None, "Sign-in page")
    fake = Choice()
    jid, run = _go(tmp_db, fake)
    assert ("sign_in", None) not in fake.acts
    assert run.slot(jid).page == 1
    assert (tmp_db.get_job(jid)["prep_error"] or "").startswith(runner.UNEXPECTED_PAGE)
    assert tmp_db.page_pattern(HOST, FP) is None or tmp_db.page_pattern(HOST, FP)["action"] != "sign_in"


def test_claudes_sign_in_on_a_page_without_a_password_box_is_not_used(tmp_db, no_claude):
    fake = Choice()
    jid, run = _go(tmp_db, fake)
    assert fake.acts == [] and run.slot(jid).page == 1
    assert tmp_db.page_pattern(HOST, FP) is None


def test_a_step_that_leaves_the_same_page_is_stuck_not_a_new_page(tmp_db, no_claude):
    """A remembered click that "worked" but left the tab on the same page: not trusted, no page 2."""
    tmp_db.save_page_pattern(HOST, FP, "continue", "click", "Sign in with email", "Learned from you")
    fake = Choice()
    jid, run = _go(tmp_db, fake)
    assert fake.acts == [("click", "Sign in with email")]
    assert run.slot(jid).page == 1
    assert tmp_db.page_pattern(HOST, FP) is None


def test_claude_is_told_sign_in_needs_a_password_box_and_to_click_the_email_choice():
    from app import ai
    text = ai.PAGE_INSTRUCTIONS
    assert "password box" in text and "Sign in with email" in text


# ---- second log (2026-12-08 02:04): "Sign in with email" opened the sign-in form, and the app stopped there ----
EMAIL = Field("#em", "Email Address", "text")
PASSWORD = Field("#pw", "Password", "password")
SIGN_IN_FORM = dict(CHOICE, buttons=["Sign In", "Create Account", "Forgot your password?"],
                    inputs=[["Email Address", "text"], ["Password", "password"]])


def test_a_click_that_opens_the_sign_in_form_signs_in_instead_of_stopping(tmp_db, monkeypatch):
    from tests.test_runner import COLOR
    monkeypatch.setattr(filler, "known_passwords", lambda host: ["pw"])
    verdicts = {FP: PageVerdict(kind="sign_in", action="click", button="Sign in with email", note="Sign-in choices"),
                filler.page_fingerprint(SIGN_IN_FORM): PageVerdict(kind="sign_in", action="sign_in", note="Sign in")}
    monkeypatch.setattr(runner, "classify_page", lambda snap, keys=(): verdicts[filler.page_fingerprint(snap)])
    fake = Choice()
    fake.snap = dict(CHOICE)
    fake.snapshot_page = lambda job_id: dict(fake.snap)

    def act(job_id, action, button=None, fills=(), on_create=None):
        fake.acts.append((action, button))
        if action == "click":  # what the log shows: the sign-in form comes up as "next" with its boxes
            fake.snap = dict(SIGN_IN_FORM)
            return "next", [EMAIL, PASSWORD, CHOOSE]
        fake.snap = dict(CHOICE, headings=["My Information"], buttons=["Save and Continue"], inputs=[["Color", "text"]])
        return "next", [COLOR]
    fake.act_on_page = act
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, fake)
    jid = ids[0]
    wait_for(lambda: states(run).get(jid) in ("ready", "error"))
    assert tmp_db.get_job(jid)["prep_error"] is None, tmp_db.get_job(jid)["prep_error"]
    assert fake.acts == [("click", "Sign in with email"), ("sign_in", None)]
    assert [q.field.label for q in run.slot(jid).plan.questions] == ["Favorite color"]
