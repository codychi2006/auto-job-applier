import threading
import time

from fastapi.testclient import TestClient

from tests.conftest import make_job
from tests.test_web import FakeSession, _no_ai, _plan


def _seed(db, n=5):
    ids = []
    for i in range(n):
        db.upsert_job(make_job(external_id=f"j{i}", title=f"Job {i}", url=f"https://boards.greenhouse.io/a/jobs/{i}"))
        ids.append(db.job_id_for("greenhouse:acme", f"j{i}"))
    db.upsert_job(make_job(external_id="li", title="LinkedIn job", url="https://www.linkedin.com/jobs/view/9"))
    return ids, db.job_id_for("greenhouse:acme", "li")


def _gate(monkeypatch):
    """Forms open, but question lookups wait until the test ends, so jobs stay in progress."""
    from app import answers, filler
    opened, release = [], threading.Event()

    class Gate(FakeSession):
        def open_job(self, job):
            opened.append(job["id"])
            return super().open_job(job)
    real = answers.lookup

    def slow_lookup(label, ftype, **kw):
        release.wait(5)
        return real(label, ftype, matcher=lambda a, b: None, classifier=answers.rule_kind)
    monkeypatch.setattr(answers, "lookup", slow_lookup)
    monkeypatch.setattr(filler, "session", lambda: Gate(_plan()))
    return opened, release


def _wait(cond, timeout=3.0):
    end = time.time() + timeout
    while not cond() and time.time() < end:
        time.sleep(0.02)


def test_jobs_page_has_checkboxes(tmp_db):
    from app.main import app
    ids, li = _seed(tmp_db, 2)
    t = TestClient(app).get("/").text
    assert 'action="/queue"' in t and f'name="job_id" value="{ids[0]}" form="queue"' in t
    assert f'name="job_id" value="{li}"' not in t  # LinkedIn jobs can't be filled
    assert 'name="batch" value="3"' in t


def test_queue_selected_runs_in_batches(tmp_db, monkeypatch):
    from app import runner
    from app.main import app
    _no_ai(monkeypatch)
    ids, li = _seed(tmp_db)
    opened, release = _gate(monkeypatch)
    picked = [ids[3], ids[0], ids[4], ids[1], li]
    r = TestClient(app).post("/queue", data={"job_id": [str(i) for i in picked], "batch": "3"},
                             follow_redirects=False)
    assert r.headers["location"] == "/review"
    _wait(lambda: len(opened) >= 3)
    time.sleep(0.2)
    assert opened == picked[:3]  # only 3 at once, in the order ticked
    run = runner.current()
    states = {s["job_id"]: s["state"] for s in run.snapshot()["slots"]}
    assert states[ids[1]] == "queued" and li not in states and ids[2] not in states
    assert tmp_db.get_setting("queue_batch", "") == "3"
    release.set()
    run.close()
    runner.close()


def test_queue_joins_active_run(tmp_db, monkeypatch):
    from app import runner
    from app.main import app
    _no_ai(monkeypatch)
    ids, _ = _seed(tmp_db)
    opened, release = _gate(monkeypatch)
    c = TestClient(app)
    c.post("/queue", data={"job_id": [str(ids[0])], "batch": "1"}, follow_redirects=False)
    _wait(lambda: len(opened) >= 1)
    r = c.post("/queue", data={"job_id": [str(ids[0]), str(ids[1]), str(ids[2])], "batch": "2"},
               follow_redirects=False)
    assert r.status_code == 303
    _wait(lambda: len(opened) >= 2)
    time.sleep(0.2)
    run = runner.current()
    assert run.size == 2 and opened == [ids[0], ids[1]]
    assert [s["job_id"] for s in run.snapshot()["slots"]] == [ids[0], ids[1], ids[2]]
    release.set()
    run.close()
    runner.close()


def test_queue_nothing_usable(tmp_db):
    from app.main import app
    _, li = _seed(tmp_db, 1)
    r = TestClient(app).post("/queue", data={"job_id": [str(li)]})
    assert r.status_code == 400 and "can be queued" in r.text
