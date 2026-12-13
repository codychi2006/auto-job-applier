"""trace7: Smartsheet Table Team (Greenhouse) picks that didn't take, sign-in after inactivity, Submit by hand."""
import shutil
from pathlib import Path

import pytest

from app import answers, fieldfix, filler

FORMS = Path(__file__).parent / "fixtures" / "forms"
EXE = shutil.which("google-chrome") or shutil.which("chromium")


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr(filler, "account_email", lambda: "")
    monkeypatch.setattr(filler, "ai_pick", lambda *a, **k: None)
    fieldfix.set_fixer(None)

    def launch(p, profile_dir):
        kw = {"executable_path": EXE} if EXE else {}
        return p.chromium.launch_persistent_context(str(tmp_path / "prof"), headless=True, **kw)
    s = filler.BrowserSession(launcher=launch)
    yield s
    s.close()
    s._thread.join(timeout=15)


def _open(session, name="react_select_v5.html"):
    job = {"id": 1, "url": (FORMS / name).as_uri(), "apply_url": None, "apply_mode": "auto"}
    return {f.label: f for f in session.open_job(job)}


def _call(session, fn):
    return session.call(lambda ctx: fn(session._pages[1]))


def _plan(fields):
    return filler.plan_fill(fields, {}, lambda l, t: answers.Lookup(None, "short", None, False))


def test_react_select_v5_pick_reads_as_kept(session):
    h = _open(session)["Are you Hispanic/Latino?"]
    problems = session.fill_job(1, _plan([h]), {h.selector: "No"}, None)
    assert problems == []
    assert _call(session, lambda p: p.inner_text(".select__single-value")) == "No"
    assert _call(session, lambda p: filler._kept(p, h, "No")) is True


def test_react_select_v5_empty_box_reads_as_not_kept(session):
    h = _open(session)["Are you Hispanic/Latino?"]
    assert _call(session, lambda p: filler._kept(p, h, "No")) is False  # the placeholder shows: nothing picked


def test_react_select_v5_pick_that_did_not_take_is_flagged(session):
    """trace7: “Are you Hispanic/Latino?” stayed empty (so “Please identify your race” never showed up) and the
    prefill reported nothing wrong."""
    h = _open(session)["Are you Hispanic/Latino?"]
    _call(session, lambda p: p.evaluate("() => { window.losePick = true; }"))
    problems = session.fill_job(1, _plan([h]), {h.selector: "No"}, None)
    assert len(problems) == 1 and "Are you Hispanic/Latino?" in problems[0]


def test_react_select_v5_multi_pick_reads_as_kept(session):
    r = _open(session)["I identify my race / ethnicity as (select all that apply):"]
    problems = session.fill_job(1, _plan([r]), {r.selector: "Asian"}, None)
    assert problems == []
    assert _call(session, lambda p: filler._kept(p, r, "Asian")) is True


# ---- the last page waits for C's Submit: the app watches the tab and marks Applied only once the site confirms ----
from app import runner  # noqa: E402
from tests.test_runner import make_run, seed, states, wait_for  # noqa: E402
from app.filler import Field  # noqa: E402
from tests.test_submit_trusted import NAME, Submitting  # noqa: E402


class Watching(Submitting):
    """The site's answer to each look at the tab after the last page (the last one repeats)."""
    def __init__(self, steps, looks, **kw):
        super().__init__(steps, **kw)
        self.looks, self.baselines = list(looks), 0

    def submit_baseline(self, job_id):
        self.baselines += 1
        return (0, 0, 0)

    def submit_state(self, job_id, before):
        return self.looks.pop(0) if len(self.looks) > 1 else self.looks[0]


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(runner, "SUBMIT_POLL_S", 0.05)


def _review_then_done(tmp_db, fake):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.save_review(ids[0], {f"a_{ids[0]}_0": "they/them"})
    wait_for(lambda: states(run).get(ids[0]) == "done")
    return ids[0], run


def test_submit_by_hand_is_marked_applied_once_the_site_confirms(tmp_db, quick):
    fake = Watching([("final", [])], ["waiting", "waiting", "submitted"], fields=[NAME])
    jid, run = _review_then_done(tmp_db, fake)
    assert fake.submitted == [] and fake.baselines == 1
    assert run.slot(jid).note.startswith(runner.FINAL_PAGE) and tmp_db.get_job(jid)["status"] != "applied"
    wait_for(lambda: tmp_db.get_job(jid)["status"] == "applied")
    slot = run.slot(jid)
    assert slot.submitted and slot.note == runner.SUBMITTED_BY_YOU


def test_last_page_not_submitted_is_never_marked_applied(tmp_db, quick):
    fake = Watching([("final", [])], ["waiting"], fields=[NAME])
    jid, run = _review_then_done(tmp_db, fake)
    import time
    time.sleep(0.5)
    assert tmp_db.get_job(jid)["status"] != "applied" and not run.slot(jid).submitted


def test_unconfirmed_app_submit_keeps_watching(tmp_db, quick):
    answers.record(NAME.label, "text", "they/them", "new", None)
    fake = Watching([("final", [])], ["waiting", "submitted"], result="unconfirmed", fields=[NAME])
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: tmp_db.get_job(ids[0])["status"] == "applied")
    assert fake.submitted == [ids[0]] and run.slot(ids[0]).note == runner.SUBMITTED_BY_YOU


def test_tab_is_seen_submitted_only_after_the_site_confirms(session):
    _open(session, "submit_by_hand.html")
    before = session.submit_baseline(1)
    assert before[0] == 1  # "Thank you for your interest" on the form itself
    assert session.submit_state(1, before) == "waiting"
    _call(session, lambda p: p.click("button"))  # Submit with a required box empty: the site refuses
    assert session.submit_state(1, before) == "waiting"
    _call(session, lambda p: (p.fill("#race", "Asian"), p.click("button")))
    assert session.submit_state(1, before) == "submitted"


# ---- signed out while the page waited for Review (Northrop Grumman on Workday): sign back in, carry on ----
from tests.test_runner import COLOR  # noqa: E402

PW = Field("#pw", "Password", "password", required=True)
EMAIL = Field("#em", "Email Address", "text", required=True)


class SignsOut(Submitting):
    """The tab signs out while the page waits; sign_back_in brings back `back` (None: the sign-in didn't work)."""
    def __init__(self, steps, back, out_at="save", **kw):
        super().__init__(steps, **kw)
        self.back, self.out, self.out_at, self.signins = back, False, out_at, 0

    def signed_out(self, job_id):
        return self.out

    def sign_back_in(self, job):
        self.signins += 1
        if self.back is None:
            return [EMAIL, PW]
        self.out = False
        self.tab[job["id"]] = {}  # the site threw away what was typed
        return list(self.back)

    def fill_job(self, job_id, plan, values, resume_path, cover=None, drafted=None):
        if self.out_at == "fill" and not self.signins:
            self.out = True
            return ["Couldn't pick “x” for “y” (Error: Page.evaluate: Execution context was destroyed)"]
        return super().fill_job(job_id, plan, values, resume_path, cover, drafted)


def _ready(tmp_db, fake, pages=None):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    return ids[0], run


def test_signed_out_before_save_signs_back_in_and_saves_the_same_page(tmp_db, monkeypatch):
    monkeypatch.setattr(filler, "account_email", lambda: "me@x.com")
    fake = SignsOut([("final", [])], back=[COLOR], fields=[COLOR])
    jid, run = _ready(tmp_db, fake)
    fake.out = True  # C was away a while: the site signed them out
    run.save_review(jid, {f"a_{jid}_0": "blue"})
    wait_for(lambda: states(run).get(jid) == "done")
    assert fake.signins == 1
    assert any(v.get("#c") == "blue" for _, v, _ in fake.filled)
    assert run.slot(jid).told == runner.SIGNED_BACK_IN


def test_signed_out_during_save_signs_back_in_and_tries_once_more(tmp_db, monkeypatch):
    monkeypatch.setattr(filler, "account_email", lambda: "me@x.com")
    fake = SignsOut([("final", [])], back=[COLOR], out_at="fill", fields=[COLOR])
    jid, run = _ready(tmp_db, fake)
    run.save_review(jid, {f"a_{jid}_0": "blue"})
    wait_for(lambda: states(run).get(jid) == "done")
    assert fake.signins == 1 and any(v.get("#c") == "blue" for _, v, _ in fake.filled)


def test_sign_in_that_does_not_work_asks_you(tmp_db, monkeypatch):
    monkeypatch.setattr(filler, "account_email", lambda: "me@x.com")
    fake = SignsOut([("final", [])], back=None, fields=[COLOR])
    jid, run = _ready(tmp_db, fake)
    fake.out = True
    run.save_review(jid, {f"a_{jid}_0": "blue"})
    wait_for(lambda: states(run).get(jid) == "error")
    assert run.slot(jid).error == runner.SIGNED_OUT and fake.filled == []


def test_signed_back_in_on_another_step_prepares_that_step(tmp_db, monkeypatch):
    monkeypatch.setattr(filler, "account_email", lambda: "me@x.com")
    other = Field("#notice", "Notice period", "text", required=True)
    fake = SignsOut([("final", [])], back=[other], fields=[COLOR])
    jid, run = _ready(tmp_db, fake)
    fake.out = True
    run.save_review(jid, {f"a_{jid}_0": "blue"})
    wait_for(lambda: states(run).get(jid) == "ready" and run.slot(jid).plan.questions[0].field.label == "Notice period")
    assert run.slot(jid).told == runner.SIGNED_BACK_IN_ELSEWHERE


def test_next_that_lands_on_sign_in_signs_back_in(tmp_db, monkeypatch):
    """A Next pressed after a long wait shows the site's sign-in page: sign in with the saved password, go on."""
    monkeypatch.setattr(filler, "account_email", lambda: "me@x.com")
    monkeypatch.setattr(filler, "known_passwords", lambda host: ["pw"])
    notice = Field("#notice", "Notice period", "text", required=True)

    class NextSignsOut(Submitting):
        acted = []

        def act_on_page(self, job_id, action, button=None, fills=(), on_create=None):
            self.acted.append(action)
            return "next", [notice]
    fake = NextSignsOut([("next", [EMAIL, PW]), ("final", [])], fields=[COLOR])
    jid, run = _ready(tmp_db, fake)
    run.save_review(jid, {f"a_{jid}_0": "blue"})
    wait_for(lambda: states(run).get(jid) == "ready" and run.slot(jid).plan.questions[0].field.label == "Notice period")
    assert fake.acted == ["sign_in"]


def test_tab_signed_out_is_signed_back_in_with_the_saved_password(session, monkeypatch):
    monkeypatch.setattr(filler, "account_email", lambda: "me@x.com")
    monkeypatch.setattr(filler, "known_passwords", lambda host: ["old", "pw123"])
    job = {"id": 1, "url": (FORMS / "signout_form.html").as_uri(), "apply_url": None, "apply_mode": "auto"}
    assert [f.label for f in session.open_job(job)] == ["First Name", "City"]
    assert session.signed_out(1) is False
    _call(session, lambda p: p.goto((FORMS / "signout_signin.html").as_uri()))  # the site signed C out
    assert session.signed_out(1) is True
    fields = session.sign_back_in(job)
    assert [f.label for f in fields] == ["First Name", "City"] and session.signed_out(1) is False


def test_sign_back_in_without_a_working_password_stays_on_sign_in(session, monkeypatch):
    monkeypatch.setattr(filler, "account_email", lambda: "me@x.com")
    monkeypatch.setattr(filler, "known_passwords", lambda host: ["wrong"])
    job = {"id": 1, "url": (FORMS / "signout_signin.html").as_uri(), "apply_url": None, "apply_mode": "auto"}
    session.call(lambda ctx: session._pages.setdefault(1, ctx.new_page()).goto(job["url"]))
    assert filler.needs_sign_in(session.sign_back_in(job))
