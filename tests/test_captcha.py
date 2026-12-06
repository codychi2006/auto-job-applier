"""CAPTCHAs: the app never solves them; it shows the tab, waits for C, and carries on by itself."""
import shutil
from pathlib import Path

import pytest

from app import filler, runner
from tests.test_runner import COLOR, FakeSession, make_run, seed, states, wait_for

FORMS = Path(__file__).parent / "fixtures" / "forms"
EXE = shutil.which("google-chrome") or shutil.which("chromium")


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr(filler, "account_email", lambda: "")

    def launch(p, profile_dir):
        kw = {"executable_path": EXE} if EXE else {}
        return p.chromium.launch_persistent_context(str(tmp_path / "prof"), headless=True, **kw)
    s = filler.BrowserSession(launcher=launch)
    yield s
    s.close()
    s._thread.join(timeout=15)


def _goto(session, name):
    def go(ctx):
        page = session._pages[1] = ctx.new_page()
        page.goto((FORMS / name).as_uri())
        page.wait_for_timeout(300)
    session.call(go)


# ---- Task 1: detection ----
def test_visible_captcha_is_found_and_goes_when_solved(session):
    _goto(session, "captcha.html")
    assert session.captcha_shown(1)
    session.call(lambda ctx: session._pages[1].click("text=Done"))
    assert not session.captcha_shown(1)


def test_invisible_recaptcha_badge_is_not_a_captcha(session):
    _goto(session, "captcha_badge.html")
    assert not session.captcha_shown(1)


# ---- Task 2: wait and resume ----
class Captcha(FakeSession):
    """Next leads to a page the app doesn't know; a CAPTCHA is on it until `solved` turns True."""
    def __init__(self, after=("final", []), **kw):
        super().__init__(fields=[COLOR], **kw)
        self.solved, self.shown, self.after, self.nexts = False, [], after, 0

    def next_page(self, job_id):
        self.nexts += 1
        return self.after if self.solved else ("unknown", [])

    def captcha_shown(self, job_id):
        return not self.solved

    def show_tab(self, job_id):
        self.shown.append(job_id)


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(runner, "CAPTCHA_POLL_S", 0.05)


def _to_captcha(tmp_db, fake):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.save_review(ids[0], {f"a_{ids[0]}_0": "blue"})
    wait_for(lambda: states(run).get(ids[0]) == "captcha")
    return ids[0], run


def test_captcha_waits_then_carries_on(tmp_db, fast):
    fake = Captcha()
    jid, run = _to_captcha(tmp_db, fake)
    assert fake.shown == [jid] and run.slot(jid).error == runner.CAPTCHA_WAIT
    assert tmp_db.get_job(jid)["prep_error"] is None
    fake.solved = True
    wait_for(lambda: states(run).get(jid) == "done")


def test_captcha_gives_up_after_the_wait(tmp_db, fast, monkeypatch):
    monkeypatch.setattr(runner, "CAPTCHA_WAIT_S", 0.2)
    jid, run = _to_captcha(tmp_db, Captcha())
    wait_for(lambda: states(run).get(jid) == "error")
    assert tmp_db.get_job(jid)["prep_error"] == runner.CAPTCHA_TIMEOUT and "Continue" in runner.CAPTCHA_TIMEOUT


def test_dropped_form_is_not_resumed(tmp_db, fast):
    fake = Captcha()
    jid, run = _to_captcha(tmp_db, fake)
    run.drop(jid)
    fake.solved = True
    import time
    time.sleep(0.5)
    assert fake.nexts == 1


class OpenCaptcha(Captcha):
    """The job page itself shows a CAPTCHA before the form."""
    def __init__(self, **kw):
        super().__init__(**kw)
        self.opens = []

    def open_job(self, job):
        self.opens.append(bool(dict(job).get("_continue")))
        return list(self.fields) if self.solved else []


def test_captcha_on_open_picks_up_from_the_tab(tmp_db, fast):
    fake = OpenCaptcha()
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "captcha")
    fake.solved = True
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    assert fake.opens == [False, True]


def test_review_page_says_solve_the_captcha(tmp_db, fast):
    from fastapi.testclient import TestClient
    from app.main import app
    jid, run = _to_captcha(tmp_db, Captcha())
    assert "Solve the CAPTCHA in the browser window" in TestClient(app).get(f"/review/{jid}").text
