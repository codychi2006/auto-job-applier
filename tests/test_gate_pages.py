"""Sign-in choice / consent-only pages aren't question pages; after C handles a paused page the run carries on."""
import time

import pytest

from app import ai, filler, runner
from app.ai_models import PageFill, PageVerdict
from app.filler import Field
from tests.test_runner import COLOR, FakeSession, make_run, seed, states, wait_for

CONSENT = Field("#c", "I confirm that I have read and understand the privacy statement", "checkbox")


# ---- Task 1 ----
def test_is_gate():
    assert filler.is_gate([CONSENT])
    assert not filler.is_gate([CONSENT, Field("#e", "Email", "email")])
    assert not filler.is_gate([Field("#r", "Willing to relocate", "checkbox")])
    assert not filler.is_gate([])


GATE = {"host": "oclc.example.com", "path": "/apply", "title": "Sign in", "headings": ["How do you want to sign in?"],
        "buttons": ["Sign in with Google", "Sign in with Facebook", "Sign in with email"],
        "inputs": [[CONSENT.label, "checkbox"]], "text": "Choose how to sign in"}


class Gate(FakeSession):
    """Opening lands on a sign-in choice page with a consent box; acting gets past it to the questions."""
    def __init__(self, **kw):
        super().__init__(fields=[CONSENT], **kw)
        self.done, self.snap, self.moved = [], dict(GATE), False

    def snapshot_page(self, job_id):
        return dict(self.snap)

    def act_on_page(self, job_id, action, button=None, fills=(), on_create=None):
        self.done.append((action, button, list(fills)))
        self.snap = dict(GATE, headings=["Application questions"], buttons=["Next"], inputs=[["Favorite color", "text"]])
        return "next", [COLOR]

    def watch_page(self, job_id):
        pass

    def recorded(self, job_id):
        return [{"type": "input", "label": CONSENT.label, "input_type": "checkbox", "value": "", "checked": True},
                {"type": "click", "text": "Sign in with email"}] if self.moved else []

    def read_tab(self, job_id):
        return ("next", [COLOR]) if self.moved else ("unknown", [])


def _claude(monkeypatch, verdict=None, exc=None):
    def fake(snap, keys=()):
        if exc:
            raise exc
        return verdict
    monkeypatch.setattr(runner, "classify_page", fake)


def _start(tmp_db, fake):
    ids = seed(tmp_db, 1)
    return ids[0], make_run(tmp_db, ids, 1, fake)


def test_gate_on_open_is_handled_not_asked(tmp_db, monkeypatch):
    _claude(monkeypatch, PageVerdict(kind="sign_in", action="click", button="Sign in with email", note="Sign-in choice",
                                     fills=[PageFill(input=CONSENT.label, profile_key="check")]))
    fake = Gate()
    jid, run = _start(tmp_db, fake)
    wait_for(lambda: states(run).get(jid) == "ready")
    assert [q.field.label for q in run.slot(jid).plan.questions] == ["Favorite color"]
    assert fake.done == [("click", "Sign in with email", [(CONSENT.label, "!check")])]


def test_gate_with_no_answer_pauses(tmp_db, monkeypatch):
    _claude(monkeypatch, exc=ai.AIStop("off"))
    jid, run = _start(tmp_db, Gate())
    wait_for(lambda: (tmp_db.get_job(jid)["prep_error"] or "").startswith(runner.UNEXPECTED_PAGE))


# ---- Task 2 ----
def test_learn_from_keeps_ticked_consent_box():
    events = [{"type": "input", "label": CONSENT.label, "input_type": "checkbox", "value": "", "checked": True},
              {"type": "click", "text": "Sign in with email"}]
    p = runner.learn_from(GATE, events, {})
    assert (p["button"], p["fills"]) == ("Sign in with email", [[CONSENT.label, "!check"]])


def test_claude_check_only_for_checkboxes(tmp_db, monkeypatch):
    snap = dict(GATE, inputs=[["Email", "email"]], buttons=["Go"])
    _claude(monkeypatch, PageVerdict(kind="other", action="click", button="Go", note="x",
                                     fills=[PageFill(input="Email", profile_key="check")]))
    fake = Gate()
    fake.snap = snap
    jid, run = _start(tmp_db, fake)
    wait_for(lambda: states(run).get(jid) == "error")
    assert fake.done == []


# ---- Task 3 ----
@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(runner, "CAPTCHA_POLL_S", 0.05)


def test_carries_on_after_c_handles_the_page(tmp_db, monkeypatch, fast):
    _claude(monkeypatch, exc=ai.AIStop("off"))
    fake = Gate()
    jid, run = _start(tmp_db, fake)
    wait_for(lambda: (tmp_db.get_job(jid)["prep_error"] or "").startswith(runner.UNEXPECTED_PAGE))
    fake.moved, fake.snap = True, dict(GATE, headings=["Application questions"], buttons=["Next"], inputs=[])
    wait_for(lambda: states(run).get(jid) == "ready")
    assert tmp_db.get_job(jid)["prep_error"] is None
    p = tmp_db.page_pattern("oclc.example.com", filler.page_fingerprint(GATE))
    assert (p["button"], p["fills"], p["source"]) == ("Sign in with email", [[CONSENT.label, "!check"]], "you")


def test_stops_watching_after_the_cap(tmp_db, monkeypatch, fast):
    monkeypatch.setattr(runner, "YOU_WAIT_S", 0.2)
    _claude(monkeypatch, exc=ai.AIStop("off"))
    fake = Gate()
    jid, run = _start(tmp_db, fake)
    wait_for(lambda: (tmp_db.get_job(jid)["prep_error"] or "").startswith(runner.UNEXPECTED_PAGE))
    time.sleep(0.5)
    assert jid not in run._captchas
    fake.moved = True
    time.sleep(0.3)
    assert states(run)[jid] == "error"


# ---- browser ----
import shutil  # noqa: E402
from pathlib import Path  # noqa: E402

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


def test_sign_in_choice_page_reads_as_gate_and_tick_then_click_works(session):
    _goto(session, "signin_choice.html")
    fields = session.call(lambda ctx: filler.scan_form_anywhere(session._pages[1]))
    assert filler.is_gate(fields)
    assert session.read_tab(1) == ("unknown", [])
    label = session.snapshot_page(1)["inputs"][0][0]
    outcome, fields = session.act_on_page(1, "click", "Sign in with email", fills=[(label, filler.TICK)])
    assert outcome == "next" and [f.label for f in fields] == ["Why do you want to work here?"]


def test_recorder_sends_ticked_state(session):
    _goto(session, "signin_choice.html")
    session.watch_page(1)
    session.call(lambda ctx: session._pages[1].check("#pp"))
    ev = session.recorded(1)
    assert ev and ev[0]["checked"] is True and ev[0]["input_type"] == "checkbox"
