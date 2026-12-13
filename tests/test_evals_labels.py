"""C's own Strong / Maybe / Poor labels for the fit eval, given blind on the Rate jobs page."""
import pytest
from fastapi.testclient import TestClient

from tests.conftest import make_job


def add(db, n, **kw):
    db.upsert_job(make_job(external_id=str(n), title=f"Job {n}", **kw))
    jid = db.job_id_for("greenhouse:acme", str(n))
    return jid


def set_pre(db, jid, pre):
    with db.db() as c:
        c.execute("UPDATE jobs SET pre_score=? WHERE id=?", (pre, jid))


def test_pick_spreads_over_the_estimate_and_skips_unusable(tmp_db):
    ids = []
    for n in range(10):
        jid = add(tmp_db, n)
        set_pre(tmp_db, jid, n * 10)
        ids.append(jid)
    closed = add(tmp_db, 100)
    with tmp_db.db() as c:
        c.execute("UPDATE jobs SET closed_at='2026-12-01' WHERE id=?", (closed,))
    add(tmp_db, 101, description="")
    assert tmp_db.pick_eval_jobs(5) == 5
    pres = sorted(tmp_db.get_job(r["job_id"])["pre_score"] for r in tmp_db.eval_jobs())
    assert pres[0] <= 10 and pres[-1] >= 80  # low and high both in
    picked = {r["job_id"] for r in tmp_db.eval_jobs()}
    assert closed not in picked
    assert tmp_db.pick_eval_jobs(5) == 5
    assert len({r["job_id"] for r in tmp_db.eval_jobs()}) == 10  # no repeats
    assert tmp_db.pick_eval_jobs(5) == 0


def test_labels(tmp_db):
    jid = add(tmp_db, 1)
    tmp_db.pick_eval_jobs(5)
    with pytest.raises(ValueError):
        tmp_db.set_eval_label(jid, "great")
    tmp_db.set_eval_label(jid, "strong")
    rows = tmp_db.eval_labeled()
    assert len(rows) == 1 and rows[0]["label"] == "strong" and rows[0]["title"] == "Job 1"


@pytest.fixture
def client(tmp_db):
    from app.main import app
    return TestClient(app)


def test_rate_page_is_blind(client, tmp_db):
    a = add(tmp_db, 1, description="Requirements: Python and SQL. Nice to have: Rust.")
    b = add(tmp_db, 2)
    with tmp_db.db() as c:
        c.execute("UPDATE jobs SET fit_score=87, fit_summary='SECRETREASON', pre_score=64 WHERE id IN (?, ?)", (a, b))
    r = client.get("/eval/rate")
    assert r.status_code == 200 and "Pick 50 jobs" in r.text
    client.post("/eval/pick", data={"n": "50"})
    client.post(f"/eval/rate/{a}", data={"label": "maybe"})
    r = client.get("/eval/rate")
    assert "1 of 2 rated" in r.text and "Job 2" in r.text
    assert "87" not in r.text and "SECRETREASON" not in r.text and "64" not in r.text
    assert tmp_db.eval_labeled()[0]["label"] == "maybe"


def test_rate_rejects_bad_label(client, tmp_db):
    a = add(tmp_db, 1)
    client.post("/eval/pick", data={"n": "50"})
    assert client.post(f"/eval/rate/{a}", data={"label": "great"}).status_code == 400


def test_profile_links_to_rate_page(client):
    assert "/eval/rate" in client.get("/profile").text
