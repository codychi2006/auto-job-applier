"""Saved steps for a page (what C told Claude) replay and carry on; a replay that doesn't get past the page never loops."""
import time

import pytest

from app import ai, filler, runner
from app.ai_models import PageVerdict
from tests.test_gate_pages import CONSENT, GATE, Gate
from tests.test_runner import COLOR, make_run, seed, states, wait_for

FP = filler.page_fingerprint(GATE)
SIGN_IN = {**GATE, "headings": ["Sign in"], "buttons": ["Submit"],
           "inputs": [["Email", "email"], ["Password", "password"]]}
STEPS = [{"do": "tick", "target": CONSENT.label, "value": None, "profile_key": None},
         {"do": "click", "target": "Sign in with email", "value": None, "profile_key": None}]


class Replay(Gate):
    """The sign-in choice page. do_steps goes to `after` (a snapshot) and reports what the tab shows."""
    def __init__(self, after, outcome="unknown", fields=(), **kw):
        super().__init__(**kw)
        self.after, self.outcome, self.out_fields, self.steps = after, outcome, list(fields), []

    def do_steps(self, job_id, steps, resume_path=None):
        self.steps.append(list(steps))
        self.snap = dict(self.after)
        return self.outcome, list(self.out_fields)

    def act_on_page(self, job_id, action, button=None, fills=(), on_create=None):
        self.snap = {**GATE, "headings": ["Application questions"], "buttons": ["Next"], "inputs": [["Color", "text"]]}
        return super().act_on_page(job_id, action, button, fills, on_create)


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(runner, "CAPTCHA_POLL_S", 0.05)


def _claude(monkeypatch, verdict=None, exc=None):
    calls = []

    def fake(snap, keys=()):
        calls.append(snap)
        if exc:
            raise exc
        return verdict
    monkeypatch.setattr(runner, "classify_page", fake)
    return calls


def _start(tmp_db, fake):
    tmp_db.save_page_pattern(GATE["host"], FP, "told", "steps", None, "tick the box and sign in with email",
                             steps=STEPS, source="told")
    ids = seed(tmp_db, 1)
    return ids[0], make_run(tmp_db, ids, 1, fake)


def test_saved_steps_that_reach_another_unknown_page_carry_on(tmp_db, monkeypatch):
    """The told steps land on a sign-in page: the app keeps going (Claude signs in), as it does right after telling."""
    monkeypatch.setattr(filler, "known_passwords", lambda host: ["pw"])
    _claude(monkeypatch, PageVerdict(kind="sign_in", action="sign_in", note="Sign-in page"))
    fake = Replay(after=SIGN_IN)
    jid, run = _start(tmp_db, fake)
    wait_for(lambda: states(run).get(jid) == "ready")
    assert fake.steps == [[("tick", CONSENT.label, None), ("click", "Sign in with email", None)]]
    assert [d[0] for d in fake.done] == ["sign_in"]
    assert tmp_db.page_pattern(GATE["host"], FP)["uses"] == 1


def test_saved_steps_that_leave_the_page_unchanged_fall_back_to_claude(tmp_db, monkeypatch):
    """Replay didn't move the page: don't trust it again here; Claude gets a look, and its answer gets past."""
    calls = _claude(monkeypatch, PageVerdict(kind="sign_in", action="click", button="Sign in with email",
                                             note="Sign-in choice"))
    fake = Replay(after=GATE)  # the steps ran but the tab still shows the same page
    jid, run = _start(tmp_db, fake)
    wait_for(lambda: states(run).get(jid) == "ready")
    assert len(fake.steps) == 1 and len(calls) == 1
    assert fake.done == [("click", "Sign in with email", [])]
    assert tmp_db.page_pattern(GATE["host"], FP)["action"] == "steps"  # C's rule is kept, not overwritten


def test_saved_steps_that_leave_the_page_unchanged_and_no_claude_pause_once(tmp_db, monkeypatch, fast):
    """No Claude either: pause for C, and the watch never re-runs the steps on the same page."""
    _claude(monkeypatch, exc=ai.AIStop("off"))
    fake = Replay(after=GATE)
    jid, run = _start(tmp_db, fake)
    wait_for(lambda: (tmp_db.get_job(jid)["prep_error"] or "").startswith(runner.UNEXPECTED_PAGE))
    time.sleep(0.4)
    assert len(fake.steps) == 1 and fake.done == []


def test_page_that_comes_back_after_replay_is_not_replayed_again(tmp_db, monkeypatch, fast):
    """The site bounces back to the same sign-in choice page after the steps: no endless re-run of the steps."""
    _claude(monkeypatch, exc=ai.AIStop("off"))
    fake = Replay(after=SIGN_IN)
    jid, run = _start(tmp_db, fake)
    wait_for(lambda: (tmp_db.get_job(jid)["prep_error"] or "").startswith(runner.UNEXPECTED_PAGE))
    fake.snap = dict(GATE)  # back to the choice page by itself: the watch notices the change and carries on
    time.sleep(0.6)
    assert len(fake.steps) == 1
    assert (tmp_db.get_job(jid)["prep_error"] or "").startswith(runner.UNEXPECTED_PAGE)


# ---- the sign-in choice page read as a question page (not a gate): replay happens while preparing it ----
SEARCH = filler.Field("#q", "Search jobs", "text")


def test_saved_steps_on_a_question_page_that_open_a_sign_in_page_carry_on(tmp_db, monkeypatch):
    """The choice page has another box, so it is prepared like questions. The saved steps run before that and land on
    the sign-in page: the app carries on from there (Claude signs in) instead of filling the old page's boxes."""
    monkeypatch.setattr(filler, "known_passwords", lambda host: ["pw"])
    _claude(monkeypatch, PageVerdict(kind="sign_in", action="sign_in", note="Sign-in page"))
    fake = Replay(after=SIGN_IN)
    fake.fields = [CONSENT, SEARCH]
    jid, run = _start(tmp_db, fake)
    wait_for(lambda: states(run).get(jid) == "ready")
    assert len(fake.steps) == 1 and [d[0] for d in fake.done] == ["sign_in"]
    assert [q.field.label for q in run.slot(jid).plan.questions] == ["Favorite color"]
    assert all(CONSENT.selector not in v and SEARCH.selector not in v for _, v in fake.prefilled)


def test_saved_steps_on_a_question_page_that_change_nothing_prepare_the_page_once(tmp_db, monkeypatch):
    _claude(monkeypatch, exc=AssertionError("Claude called"))
    fake = Replay(after=dict(GATE, inputs=[[CONSENT.label, "checkbox"], ["Search jobs", "text"]]))
    fake.fields = [CONSENT, SEARCH]
    fake.snap = dict(fake.after)
    tmp_db.save_page_pattern(GATE["host"], filler.page_fingerprint(fake.after), "told", "steps", None, "x",
                             steps=STEPS, source="told")
    jid, run = _start(tmp_db, fake)
    wait_for(lambda: states(run).get(jid) in ("ready", "done"))  # nothing to answer: it may carry on by itself
    time.sleep(0.2)
    assert len(fake.steps) == 1
