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
