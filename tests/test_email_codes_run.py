"""A run that reaches a page asking for an emailed code or link: the app reads it from Gmail and carries on."""
import pytest

from app import filler, mailcodes, runner, trace
from app.ai_models import PageVerdict
from app.filler import Field
from tests.test_runner import states
from tests.test_unknown_pages import Unknown, _claude, _go, _snap

CODE_SNAP = _snap(host="jobs.x.com", headings=["Check your email"], buttons=["Verify", "Resend code"],
                  inputs=[["Verification code", "text"]])
LINK_SNAP = _snap(host="jobs.x.com", headings=["We sent you an email"], buttons=["Resend"], inputs=[])
CODE_VERDICT = PageVerdict(kind="verification", action="enter_code", button="Verify", code_input="Verification code",
                           note="Emailed code")


@pytest.fixture
def gmail(tmp_db):
    tmp_db.set_setting("gmail_address", "me@gmail.com")
    tmp_db.set_setting("gmail_app_password", "abcd efgh ijkl mnop")
    return tmp_db


def _mail(monkeypatch, found=None, codes=None):
    calls = []
    codes = list(codes or [])

    def fake(host, since, want="code", **kw):
        calls.append((host, since, want))
        if codes:
            return mailcodes.Found(codes.pop(0), None, "x.com")
        return found
    monkeypatch.setattr(mailcodes, "fetch", fake)
    return calls


def test_enter_code_types_code_and_presses_button(gmail, monkeypatch):
    _claude(monkeypatch, CODE_VERDICT)
    calls = _mail(monkeypatch, mailcodes.Found("482913", None, "x.com"))
    fake = Unknown(snap=CODE_SNAP)
    jid, run = _go(gmail, fake)
    assert states(run)[jid] == "done"
    assert fake.done == [("click", "Verify", [("Verification code", "482913")], False)]
    assert calls and calls[0][0] == "jobs.x.com" and calls[0][2] == "code"
    p = gmail.page_pattern("jobs.x.com", filler.page_fingerprint(CODE_SNAP))
    assert p["action"] == "enter_code" and p["fills"] == [["Verification code", mailcodes.CODE_KEY]]
    assert "482913" not in str(p)


def test_remembered_enter_code_fetches_fresh_code(gmail, monkeypatch):
    _claude(monkeypatch, exc=AssertionError("Claude called"))
    gmail.save_page_pattern("jobs.x.com", filler.page_fingerprint(CODE_SNAP), "verification", "enter_code", "Verify",
                            "Emailed code", fills=[["Verification code", mailcodes.CODE_KEY]])
    calls = _mail(monkeypatch, codes=["555777"])
    fake = Unknown(snap=CODE_SNAP)
    jid, run = _go(gmail, fake)
    assert fake.done == [("click", "Verify", [("Verification code", "555777")], False)] and len(calls) == 1


def test_enter_code_without_settings_pauses_as_today(tmp_db, monkeypatch):
    _claude(monkeypatch, CODE_VERDICT)
    calls = _mail(monkeypatch, mailcodes.Found("482913", None, "x.com"))
    fake = Unknown(snap=CODE_SNAP)
    jid, run = _go(tmp_db, fake)
    assert tmp_db.get_job(jid)["prep_error"].startswith(runner.UNEXPECTED_PAGE)
    assert calls == [] and fake.done == []


def test_enter_code_timeout_pauses_with_message(gmail, monkeypatch):
    _claude(monkeypatch, CODE_VERDICT)
    _mail(monkeypatch, None)
    fake = Unknown(snap=CODE_SNAP)
    jid, run = _go(gmail, fake)
    assert gmail.get_job(jid)["prep_error"] == runner.NO_EMAIL_CODE and fake.done == []


def test_gmail_error_pauses_with_masked_reason(gmail, monkeypatch):
    _claude(monkeypatch, CODE_VERDICT)

    def boom(*a, **k):
        raise mailcodes.MailError("Gmail refused the sign-in: Invalid credentials")
    monkeypatch.setattr(mailcodes, "fetch", boom)
    jid, run = _go(gmail, Unknown(snap=CODE_SNAP))
    err = gmail.get_job(jid)["prep_error"]
    assert "Invalid credentials" in err and "abcd" not in err


def test_enter_code_refuses_password_box(gmail, monkeypatch):
    snap = dict(CODE_SNAP, inputs=[["Verification code", "password"]])
    _claude(monkeypatch, CODE_VERDICT)
    calls = _mail(monkeypatch, mailcodes.Found("482913", None, "x.com"))
    fake = Unknown(snap=snap)
    jid, run = _go(gmail, fake)
    assert fake.done == [] and calls == []


def test_enter_code_refuses_submit_button(gmail, monkeypatch):
    snap = dict(CODE_SNAP, buttons=["Submit application"])
    _claude(monkeypatch, CODE_VERDICT.model_copy(update={"button": "Submit application"}))
    calls = _mail(monkeypatch, mailcodes.Found("482913", None, "x.com"))
    fake = Unknown(snap=snap)
    jid, run = _go(gmail, fake)
    assert fake.done == [] and calls == []


class LinkSession(Unknown):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.links = []

    def open_link(self, job_id, url):
        self.links.append(url)
        self.snap = dict(self.snap, headings=["Email verified"])
        return "final", []


def test_open_link_opens_and_rereads(gmail, monkeypatch):
    _claude(monkeypatch, PageVerdict(kind="email_step", action="open_link", note="Verify by link"))
    calls = _mail(monkeypatch, mailcodes.Found(None, "https://jobs.x.com/verify?t=1", "x.com"))
    fake = LinkSession(snap=LINK_SNAP)
    jid, run = _go(gmail, fake)
    assert fake.links == ["https://jobs.x.com/verify?t=1"] and calls[0][2] == "link"
    assert gmail.get_job(jid)["prep_error"] is None
    assert gmail.page_pattern("jobs.x.com", filler.page_fingerprint(LINK_SNAP))["action"] == "open_link"


PW = Field("#pw", "Password", "password")


class SignInSession(LinkSession):
    """Next leads to a sign-in form that won't let the app in until the email is verified."""
    def __init__(self, **kw):
        super().__init__(**kw)
        self.verified = False

    def next_page(self, job_id):
        return "next", [PW]

    def open_link(self, job_id, url):
        self.links.append(url)
        self.verified = True
        return "unknown", []

    def act_on_page(self, job_id, action, button=None, fills=(), on_create=None):
        self.done.append((action, button))
        return ("final", []) if self.verified and action == "sign_in" else ("stuck", [])


SIGN_IN_VERDICT = PageVerdict(kind="sign_in", action="sign_in", note="Sign in")


def test_sign_in_failed_tries_link_then_signs_in(gmail, monkeypatch):
    _claude(monkeypatch, SIGN_IN_VERDICT)
    gmail.save_site_account("jobs.x.com", "me@gmail.com", "Pw1!", None)
    calls = _mail(monkeypatch, mailcodes.Found(None, "https://jobs.x.com/activate/1", "x.com"))
    fake = SignInSession(snap=_snap(host="jobs.x.com", inputs=[["Email", "email"], ["Password", "password"]]))
    jid, run = _go(gmail, fake)
    assert fake.links == ["https://jobs.x.com/activate/1"] and ("sign_in", None) in fake.done
    assert calls[0][2] == "link"
    assert gmail.get_job(jid)["prep_error"] is None


def test_sign_in_failed_without_email_setup_pauses_as_today(tmp_db, monkeypatch):
    _claude(monkeypatch, SIGN_IN_VERDICT)
    tmp_db.save_site_account("jobs.x.com", "me@gmail.com", "Pw1!", None)
    calls = _mail(monkeypatch, None)
    fake = SignInSession(snap=_snap(host="jobs.x.com", inputs=[["Email", "email"], ["Password", "password"]]))
    jid, run = _go(tmp_db, fake)
    assert tmp_db.get_job(jid)["prep_error"].startswith(runner.UNEXPECTED_PAGE) and calls == [] and fake.links == []


def test_sign_in_failed_and_no_link_pauses_as_today(gmail, monkeypatch):
    _claude(monkeypatch, SIGN_IN_VERDICT)
    gmail.save_site_account("jobs.x.com", "me@gmail.com", "Pw1!", None)
    calls = _mail(monkeypatch, None)
    fake = SignInSession(snap=_snap(host="jobs.x.com", inputs=[["Email", "email"], ["Password", "password"]]))
    jid, run = _go(gmail, fake)
    assert gmail.get_job(jid)["prep_error"].startswith(runner.UNEXPECTED_PAGE) and len(calls) == 1


def test_code_not_in_trace(gmail, monkeypatch):
    _claude(monkeypatch, CODE_VERDICT)
    _mail(monkeypatch, mailcodes.Found("482913", None, "x.com"))
    _go(gmail, Unknown(snap=CODE_SNAP))
    log = trace.path().read_text() if trace.path().exists() else ""
    assert "482913" not in log and "abcd" not in log
    assert "mail.fetch" in log


# ---- the browser: open the emailed link in a new tab, then pick the application tab up again ----
from tests.test_unknown_pages import FORMS, _open, session  # noqa: E402,F401


def test_browser_open_link_reloads_job_tab(session):
    _open(session, "verify_wait.html")
    pages_before = session.call(lambda ctx: len(ctx.pages))
    outcome, fields = session.open_link(1, (FORMS / "verified.html").as_uri())
    assert outcome == "next" and [f.label for f in fields] == ["Why do you want to work here?"]
    assert session.call(lambda ctx: len(ctx.pages)) == pages_before  # the link's tab was closed


def test_browser_open_link_refuses_non_web_links(session):
    _open(session, "verify_wait.html")
    with pytest.raises(ValueError):
        session.open_link(1, "javascript:alert(1)")
