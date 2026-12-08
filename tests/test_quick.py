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


def test_best_queue_filters_and_orders(tmp_db):
    from app.main import best_queue
    _seed(tmp_db)
    assert [j["external_id"] for j in best_queue(70)] == ["a", "e"]


def test_best_queue_excludes_blocked(tmp_db):
    from app.main import best_queue
    _seed(tmp_db)
    assert "d" not in [j["external_id"] for j in best_queue(0)]


def test_queue_best_opens_n(tmp_db, monkeypatch):
    import time
    from app import filler, runner
    from app.main import app
    _no_ai(monkeypatch)
    _seed(tmp_db)
    opened = []

    class S(FakeSession):
        def open_job(self, job):
            opened.append(job["external_id"])
            return super().open_job(job)
    monkeypatch.setattr(filler, "session", lambda: S(_plan()))
    c = TestClient(app)
    r = c.post("/queue/best", data={"min_score": "50", "batch": "2"}, follow_redirects=False)
    assert r.headers["location"] == "/review"
    end = time.time() + 3
    while len(opened) < 2 and time.time() < end:
        time.sleep(0.02)
    time.sleep(0.1)
    assert opened == ["a", "e"]


def test_jobs_page_offers_queue_best_and_no_quick_lane(tmp_db):
    from app.main import app
    _seed(tmp_db)
    c = TestClient(app)
    t = c.get("/").text
    assert 'action="/queue/best"' in t and 'name="min_score"' in t and "2 jobs at 70+" in t
    assert 'href="/quick"' not in t
    assert c.get("/quick").status_code == 404


def test_queue_best_joins_a_running_run(tmp_db, monkeypatch):
    from app import filler
    from app.main import app
    _no_ai(monkeypatch)
    _seed(tmp_db)
    monkeypatch.setattr(filler, "session", lambda: FakeSession(_plan()))
    c = TestClient(app)
    c.post("/queue/best", data={"min_score": "85", "batch": "1"})
    r = c.post("/queue/best", data={"min_score": "70", "batch": "2"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/review"
