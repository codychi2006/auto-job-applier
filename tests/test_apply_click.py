"""The job posting only shows an "Apply" button: click through to the form, never click a real submit."""
import shutil
from pathlib import Path

import pytest

from app import filler, runner
from tests.test_runner import FakeSession, make_run, seed, states, wait_for

FORMS = Path(__file__).parent / "fixtures" / "forms"
EXE = shutil.which("google-chrome") or shutil.which("chromium")


def test_looks_like_application():
    F = filler.Field
    assert not filler.looks_like_application([F("#q", "Search jobs", "search")])
    assert not filler.looks_like_application([F("#e", "Email for job alerts", "email")])
    assert filler.looks_like_application([F("#f", "First Name", "text")])
    assert filler.looks_like_application([F("#r", "Resume", "file")])


@pytest.fixture
def session(tmp_path):
    def launch(p, profile_dir):
        kw = {"executable_path": EXE} if EXE else {}
        return p.chromium.launch_persistent_context(str(tmp_path / "prof"), headless=True, **kw)
    s = filler.BrowserSession(launcher=launch)
    yield s
    s.close()
    s._thread.join(timeout=15)  # let Chrome shut down before the timing-sensitive runner tests


def _job(name, jid=1):
    return {"id": jid, "url": (FORMS / name).as_uri(), "apply_url": None, "apply_mode": "auto"}


def test_follows_apply_link_to_form(session):
    fields = session.open_job(_job("posting_link.html"))
    assert any("First Name" in f.label for f in fields)
    assert session.call(lambda ctx: session._pages[1].url).endswith("greenhouse.html")
    assert session.call(lambda ctx: len(ctx.pages)) <= 2  # target=_blank didn't leave an extra tab


def test_clicks_apply_button_but_never_submit(session):
    fields = session.open_job(_job("posting_button.html"))
    labels = {f.label for f in fields}
    assert "First Name" in labels and "Resume" in labels
    page_state = session.call(lambda ctx: session._pages[1].evaluate(
        "() => [window.SUBMITTED || 0, !!document.getElementById('fn')]"))
    assert page_state == [0, True]


def test_page_with_no_form_returns_no_fields(session):
    assert session.open_job(_job("posting_none.html")) == []


def test_application_form_is_left_alone(session):
    fields = session.open_job(_job("greenhouse.html"))
    assert len(fields) > 3


class NoFormSession(FakeSession):
    def open_job(self, job):
        self.opened.append(job["external_id"])
        return []


def test_no_form_goes_to_later_with_clear_message(tmp_db):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, NoFormSession())
    wait_for(lambda: tmp_db.get_job(ids[0])["prep_error"] == runner.NO_FORM)
    assert states(run)[ids[0]] == "error"


def test_workday_style_apply_then_apply_manually_reaches_sign_in(session):
    fields = session.open_job(_job("workday_posting.html"))
    assert filler.needs_sign_in(fields)
    assert session.call(lambda ctx: session._pages[1].url).endswith("workday_signin.html")


class SignInSession(FakeSession):
    def open_job(self, job):
        return [filler.Field("#e", "Email Address", "email"), filler.Field("#p", "Password", "password")]


def test_sign_in_wall_goes_to_later_with_clear_message(tmp_db):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, SignInSession())
    wait_for(lambda: tmp_db.get_job(ids[0])["prep_error"] == runner.SIGN_IN)
    assert states(run)[ids[0]] == "error"


def test_workday_late_loading_box_picks_apply_manually(session):
    fields = session.open_job(_job("workday_late.html"))
    assert filler.needs_sign_in(fields)
    assert session.call(lambda ctx: session._pages[1].evaluate("() => window.AUTOFILL || 0")) == 0


def test_workday_given_name_counts_as_application():
    assert filler.looks_like_application([filler.Field("#g", "Given Name(s)", "text")])
