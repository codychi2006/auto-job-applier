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
