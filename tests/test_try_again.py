"""Try again with Claude (For later): Claude gets a fresh look at where the job stopped, and C can add a note."""
import pytest
from fastapi.testclient import TestClient

from app import filler, runner
from app.ai_models import PageStep, PageSteps, PageVerdict
from tests.test_runner import COLOR, FakeSession, seed, states, wait_for

SNAP = {"host": "jobs.x.com", "path": "/job", "title": "Job", "headings": ["About the role"],
        "buttons": ["Start application", "Share"], "inputs": [], "text": "About the role"}
FP = filler.page_fingerprint(SNAP)


class NoForm(FakeSession):
    """The job page has no form; Start application (by a click or C's note) goes to the form."""
    def __init__(self):
        super().__init__(fields=[COLOR])
        self.done, self.steps, self.snap = [], [], dict(SNAP)

    def open_job(self, job):
        self.opened.append(job["external_id"])
        return []

    def snapshot_page(self, job_id):
        return dict(self.snap)

    def _to_form(self):
        self.snap = {**SNAP, "path": "/apply", "headings": ["Application"], "inputs": [["Favorite color", "text"]]}
        return "next", [COLOR]

    def act_on_page(self, job_id, action, button=None, fills=(), on_create=None):
        self.done.append((action, button))
        return self._to_form()

    def do_steps(self, job_id, steps, resume_path=None):
        self.steps.append(list(steps))
        return self._to_form()


def _claude(monkeypatch, verdict):
    calls = []

    def fake(snap, keys=()):
        calls.append(snap)
        return verdict
    monkeypatch.setattr(runner, "classify_page", fake)
    return calls


def _start(tmp_db, fake, **flags):
    jid = seed(tmp_db, 1)[0]
    job = {**dict(tmp_db.get_job(jid)), **flags}
    runner.close()
    run = runner.start_run(1, lambda exclude: None, lambda l, t: None, profile=lambda: {}, resume_path=lambda: None,
                           session=lambda: fake, queue=[job], interpret=lambda *a: ("", ""))
    wait_for(lambda: states(run).get(jid) in ("ready", "error", "done"), timeout=10)
    return jid, run


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    runner.close()


def test_no_form_page_stops_without_claude_normally(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, PageVerdict(kind="continue", action="click", button="Start application", note="Job page"))
    jid, run = _start(tmp_db, NoForm())
    assert states(run)[jid] == "error" and calls == []
    assert tmp_db.get_job(jid)["prep_error"].startswith(runner.NO_FORM)


def test_try_again_with_claude_lets_claude_act_on_a_no_form_page(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, PageVerdict(kind="continue", action="click", button="Start application", note="Job page"))
    fake = NoForm()
    jid, run = _start(tmp_db, fake, _claude=True)
    assert len(calls) == 1 and fake.done == [("click", "Start application")] and states(run)[jid] == "ready"


def test_try_again_with_claude_keeps_no_form_message_when_claude_cant_act(tmp_db, monkeypatch):
    _claude(monkeypatch, PageVerdict(kind="other", action="ask", note="A login wall"))
    jid, run = _start(tmp_db, NoForm(), _claude=True)
    err = tmp_db.get_job(jid)["prep_error"]
    assert states(run)[jid] == "error" and err.startswith(runner.NO_FORM) and "A login wall" in err


def test_note_runs_where_the_job_stops(tmp_db, monkeypatch):
    _claude(monkeypatch, PageVerdict(kind="other", action="ask", note="Not sure"))
    monkeypatch.setattr(runner, "follow_instruction", lambda snap, text, qs, keys: PageSteps(
        steps=[PageStep(do="click", target="Start application")], note="clicked Start application"))
    fake = NoForm()
    jid, run = _start(tmp_db, fake, _claude=True, _tell="click Start application")
    wait_for(lambda: states(run)[jid] == "ready", timeout=10)
    assert fake.steps == [[("click", "Start application", None)]] and tmp_db.get_job(jid)["prep_error"] is None
    assert tmp_db.page_pattern("jobs.x.com", FP)["source"] == "told"


def test_failed_page_forgets_claudes_rule_but_not_yours(tmp_db, monkeypatch):
    _claude(monkeypatch, PageVerdict(kind="other", action="ask", note="Not sure"))
    jid, run = _start(tmp_db, NoForm(), _claude=True)
    tmp_db.save_page_pattern("jobs.x.com", FP, "job_page", "click", "Share", "Job page")
    runner.forget_failed_page(jid)
    assert tmp_db.page_pattern("jobs.x.com", FP) is None
    _start(tmp_db, NoForm(), _claude=True)
    tmp_db.save_page_pattern("jobs.x.com", FP, "told", "steps", None, "click Start application", source="told",
                             steps=[{"do": "click", "target": "Start application"}])
    runner.forget_failed_page(jid)
    assert tmp_db.page_pattern("jobs.x.com", FP)["source"] == "told"


# ---- the web side ----
@pytest.fixture
def client(tmp_db):
    from app.main import app
    return TestClient(app)


def test_retry_reopens_with_claude_and_the_note(client, tmp_db, monkeypatch):
    from app import main
    jid = seed(tmp_db, 1)[0]
    tmp_db.update_job(jid, prep_error="Stuck")
    got = []
    monkeypatch.setattr(main, "_start_or_join", lambda job: got.append(dict(job)))
    monkeypatch.setattr(runner, "current", lambda: None)
    r = client.post(f"/later/{jid}/retry", data={"text": "click Start application"}, follow_redirects=False)
    assert r.status_code == 303 and got[0]["_claude"] is True and got[0]["_tell"] == "click Start application"
    assert tmp_db.get_job(jid)["prep_error"] is None


def test_retry_with_a_note_on_a_stopped_tab_tells_claude_there(client, tmp_db, monkeypatch):
    from app import main
    jid = seed(tmp_db, 1)[0]
    told, opened = [], []

    class Run:
        active = True

        def slot(self, job_id):
            return type("S", (), {"state": "error"})()

        def tell(self, job_id, text):
            told.append((job_id, text))
            return "done"
    monkeypatch.setattr(runner, "current", lambda: Run())
    monkeypatch.setattr(main, "_start_or_join", lambda job: opened.append(job))
    client.post(f"/later/{jid}/retry", data={"text": "click Start application"}, follow_redirects=False)
    assert told == [(jid, "click Start application")] and opened == []


def test_for_later_offers_try_again_with_claude_and_a_note(client, tmp_db):
    jid = seed(tmp_db, 1)[0]
    tmp_db.update_job(jid, prep_error="Stuck")
    text = client.get("/review").text
    assert "Try again with Claude" in text and 'name="text"' in text and "Tell Claude what to do</a>" not in text
