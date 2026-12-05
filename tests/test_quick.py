import pytest
from fastapi.testclient import TestClient

from tests.conftest import make_job
from tests.test_web import FakeSession, _no_ai, _plan


def _seed(db):
    rows = [("a", 90, "new", "https://boards.greenhouse.io/a/jobs/1"),
            ("b", 60, "new", "https://boards.greenhouse.io/a/jobs/2"),
            ("c", 80, "applied", "https://boards.greenhouse.io/a/jobs/3"),
            ("d", 85, "saved", "https://www.linkedin.com/jobs/view/4"),
            ("e", 75, "saved", "https://jobs.lever.co/x/5"),
            ("f", None, "new", "https://jobs.lever.co/x/6")]
    for ext, score, status, url in rows:
        db.upsert_job(make_job(external_id=ext, title=f"Job {ext}", url=url))
        jid = db.job_id_for("greenhouse:acme", ext)
        db.update_job(jid, fit_score=score, status=status)


def test_quick_queue_filters_and_orders(tmp_db):
    from app.main import quick_queue
    _seed(tmp_db)
    assert [j["external_id"] for j in quick_queue(70)] == ["a", "e"]


def test_quick_excludes_blocked(tmp_db):
    from app.main import quick_queue
    _seed(tmp_db)
    assert "d" not in [j["external_id"] for j in quick_queue(0)]


def test_quick_next_opens_batch(tmp_db, monkeypatch):
    from app import filler
    from app.main import app
    _no_ai(monkeypatch)
    _seed(tmp_db)
    opened = []

    class S(FakeSession):
        def open_job(self, job, profile, lookup):
            opened.append(job["external_id"])
            return super().open_job(job, profile, lookup)
    monkeypatch.setattr(filler, "session", lambda: S(_plan()))
    c = TestClient(app)
    r = c.post("/quick/next", data={"min_score": "50", "batch": "2"})
    assert opened == ["a", "e"]
    assert r.text.count("<b>Why do you want to work at Acme?</b>") == 2


def test_quick_page_shows_count(tmp_db):
    from app.main import app
    _seed(tmp_db)
    t = TestClient(app).get("/quick?min_score=70").text
    assert "2 jobs" in t
