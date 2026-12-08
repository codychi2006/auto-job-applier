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
