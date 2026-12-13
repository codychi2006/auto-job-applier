import pytest
from fastapi.testclient import TestClient

from app import metrics
from tests.conftest import make_job


def call(db, **kw):
    row = dict(at=db.now(), purpose="FitScore", model="claude-sonnet-5-5", backend="api", prompt_version="aaaa1111",
               job_id=None, input_tokens=100, output_tokens=10, cost_usd=0.01, latency_ms=1000, ok=1, error=None)
    row.update(kw)
    with db.db() as c:
        c.execute(f"INSERT INTO ai_calls({', '.join(row)}) VALUES({', '.join('?' for _ in row)})", list(row.values()))


def run(db, **kw):
    row = dict(job_id=1, started_at=db.now(), finished_at=db.now(), review_s=60, pages=2, auto_pages=1,
               outcome="ready_for_you")
    row.update(kw)
    with db.db() as c:
        c.execute(f"INSERT INTO app_runs({', '.join(row)}) VALUES({', '.join('?' for _ in row)})", list(row.values()))


def test_summary_empty(tmp_db):
    s = metrics.summary(30)
    assert s["ai"]["calls"] == 0 and s["ai"]["failure_rate"] is None and s["ai"]["cost_per_app"] is None
    assert s["apps"]["started"] == 0 and s["apps"]["median_min"] is None
    assert s["answers"]["changed_share"] is None and s["responses"]["interview_rate"] is None
    assert s["by_purpose"] == [] and s["by_version"] == []


def test_summary_numbers(tmp_db):
    call(tmp_db, job_id=1, cost_usd=0.02, latency_ms=1000)
    call(tmp_db, job_id=1, cost_usd=0.04, latency_ms=3000)
    call(tmp_db, job_id=2, cost_usd=0.06, latency_ms=2000, purpose="PageRead", prompt_version="bbbb2222")
    call(tmp_db, cost_usd=None, ok=0, error="refused", latency_ms=500)  # batch call, untagged, failed
    call(tmp_db, at="2020-01-01T00:00:00+00:00", cost_usd=5.0)          # outside 30 days
    run(tmp_db, job_id=1, outcome="submitted_by_app", review_s=0)
    run(tmp_db, job_id=2, outcome="ready_for_you", review_s=120)
    run(tmp_db, job_id=3, outcome="failed", finished_at=None)
    with tmp_db.db() as c:
        for action in ("changed", "confirmed", "confirmed", "confirmed", "auto", "new"):
            c.execute("INSERT INTO question_log(question_id, job_id, answer, action, at) VALUES(1,1,'x',?,?)",
                      (action, tmp_db.now()))
    for i in range(4):
        tmp_db.upsert_job(make_job(external_id=str(i)))
    for j, status in zip(tmp_db.list_jobs(),
                         ["applied", "applied", "interviewing", "rejected"]):
        tmp_db.update_job(j["id"], status=status, applied_at=tmp_db.now())

    s = metrics.summary(30)
    ai = s["ai"]
    assert ai["calls"] == 4 and ai["failures"] == 1 and ai["failure_rate"] == pytest.approx(0.25)
    assert ai["cost"] == pytest.approx(0.12) and ai["cost_per_app"] == pytest.approx(0.06)
    assert ai["median_ms"] == 1500
    purposes = {p["purpose"]: p for p in s["by_purpose"]}
    assert purposes["FitScore"]["calls"] == 3 and purposes["PageRead"]["cost"] == pytest.approx(0.06)
    assert {v["version"] for v in s["by_version"]} == {"aaaa1111", "bbbb2222"}
    apps = s["apps"]
    assert (apps["started"], apps["reached_submit"], apps["by_app"], apps["failed"]) == (3, 2, 1, 1)
    assert apps["median_review_min"] == pytest.approx(1.0)
    assert s["answers"]["changed_share"] == pytest.approx(0.25) and s["answers"]["auto"] == 1
    r = s["responses"]
    assert (r["applied"], r["interviewing"], r["rejected"]) == (4, 1, 1)
    assert r["interview_rate"] == pytest.approx(0.25)

    assert metrics.summary(None)["ai"]["calls"] == 5  # all time


def test_stats_page_renders(tmp_db):
    from app.main import app
    client = TestClient(app)
    call(tmp_db, job_id=1)
    page = client.get("/stats?days=7")
    assert page.status_code == 200 and "Cost per application" in page.text and "FitScore" in page.text
    assert client.get("/stats?days=all").status_code == 200
    assert 'href="/stats"' in client.get("/").text
