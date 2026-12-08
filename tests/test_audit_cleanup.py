"""The audit cleanup: features the human-style filling made redundant are gone, overlapping ones merged."""
import pytest
from fastapi.testclient import TestClient

from tests.conftest import make_job
from tests.test_web import FakeSession, _no_ai, _plan, wait_review


@pytest.fixture
def client(tmp_db):
    from app.main import app
    return TestClient(app)


@pytest.fixture
def ready(client, tmp_db, monkeypatch):
    """A job prepared and waiting on Review."""
    from app import filler
    _no_ai(monkeypatch)
    tmp_db.upsert_job(make_job())
    jid = tmp_db.list_jobs()[0]["id"]
    fake = FakeSession(_plan())
    monkeypatch.setattr(filler, "session", lambda: fake)
    client.post(f"/jobs/{jid}/prepare", follow_redirects=False)
    return jid, wait_review(client, jid)


def test_review_has_no_save_page_for_debugging(client, ready):
    jid, r = ready
    assert "Save page for debugging" not in r.text and f"/review/{jid}/snapshot" not in r.text
    assert client.post(f"/review/{jid}/snapshot").status_code in (404, 405)


# ---- Review after the app pressed Submit ----
def _done_run(monkeypatch, jid, **kw):
    from app import runner
    slot = runner.Slot(jid, "Engineer", "Acme", state="done", **kw)

    class Run:
        notice, active, stopped, size = None, False, False, 1

        def slot(self, job_id):
            return slot if job_id == jid else None

        def snapshot(self):
            return {"slots": [{"job_id": jid, "title": "Engineer", "company": "Acme", "state": "done", "error": None,
                               "page": 1, "submitted": slot.submitted}], "active": False, "notice": None,
                    "stopped": False, "size": 1}
    monkeypatch.setattr(runner, "current", lambda: Run())
    return slot


def test_submitted_job_has_no_press_submit_or_i_submitted_it(client, tmp_db, monkeypatch):
    from app import runner
    tmp_db.upsert_job(make_job())
    jid = tmp_db.list_jobs()[0]["id"]
    _done_run(monkeypatch, jid, note=runner.SUBMITTED, submitted=True)
    r = client.get(f"/review/{jid}").text
    assert runner.SUBMITTED in r and "press Submit there" not in r and "I submitted it" not in r
    lst = client.get("/review").text
    assert "I submitted it" not in lst and "Submitted" in lst


def test_unsubmitted_done_job_keeps_i_submitted_it(client, tmp_db, monkeypatch):
    from app import runner
    tmp_db.upsert_job(make_job())
    jid = tmp_db.list_jobs()[0]["id"]
    _done_run(monkeypatch, jid, note=runner.FINAL_PAGE)
    r = client.get(f"/review/{jid}").text
    assert "press Submit there" in r and "I submitted it" in r
    assert "I submitted it" in client.get("/review").text


def test_ready_form_says_trusted_jobs_are_submitted(client, ready):
    jid, r = ready
    assert "Nothing is submitted" not in r.text and "Profile" in r.text
    assert "Claude reads the whole page again" in r.text


def test_queue_button_no_longer_says_you_always_press_submit(client, tmp_db):
    assert "Nothing is submitted: you press Submit in each tab yourself" not in client.get("/").text
