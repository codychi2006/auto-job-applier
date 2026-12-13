"""Responsible-use limits: a fit-score floor for Queue best jobs and a daily application cap."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import limits
from tests.conftest import make_job


def _applied(db, n, when):
    for i in range(n):
        db.upsert_job(make_job(external_id=f"a{when.isoformat()}{i}"))
    for j in db.list_jobs(limit=5000):
        if not j["applied_at"] and j["status"] == "new":
            db.update_job(j["id"], status="applied", applied_at=when.isoformat(timespec="seconds"))
            n -= 1
            if n == 0:
                break


def test_defaults(tmp_db):
    assert limits.fit_floor() == 60 and limits.daily_cap() == 25


def test_counts_only_today_local(tmp_db):
    now = datetime.now(timezone.utc)
    _applied(tmp_db, 2, now)
    _applied(tmp_db, 1, now - timedelta(days=2))
    assert limits.applied_today() == 2


def test_local_day_boundary(tmp_db, monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    import time
    time.tzset()
    try:
        local_midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        _applied(tmp_db, 1, (local_midnight + timedelta(minutes=5)).astimezone(timezone.utc))  # today local
        _applied(tmp_db, 1, (local_midnight - timedelta(minutes=5)).astimezone(timezone.utc))  # yesterday local
        assert limits.applied_today() == 1
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()


def test_bad_timestamp_ignored(tmp_db):
    tmp_db.upsert_job(make_job())
    jid = tmp_db.list_jobs()[0]["id"]
    tmp_db.update_job(jid, status="applied", applied_at="not a date")
    assert limits.applied_today() == 0


def test_cap_reached(tmp_db):
    tmp_db.set_setting("daily_cap", "2")
    _applied(tmp_db, 1, datetime.now(timezone.utc))
    assert not limits.cap_reached()
    _applied(tmp_db, 1, datetime.now(timezone.utc))
    assert limits.cap_reached()
    tmp_db.set_setting("daily_cap", "0")
    assert not limits.cap_reached()


@pytest.fixture
def client(tmp_db):
    from app.main import app
    return TestClient(app)


def test_queue_best_never_below_floor(client, tmp_db):
    from app import main
    client.post("/queue/best", data={"min_score": "10"})
    assert tmp_db.get_setting("quick_min_score", "") == "60"
    client.post("/queue/best", data={"min_score": "85"})
    assert tmp_db.get_setting("quick_min_score", "") == "85"
    tmp_db.set_setting("quick_min_score", "20")
    assert main.best_min() == 60


def test_queue_best_refused_at_cap(client, tmp_db):
    tmp_db.set_setting("daily_cap", "1")
    _applied(tmp_db, 1, datetime.now(timezone.utc))
    r = client.post("/queue/best", data={"min_score": "70"})
    assert r.status_code == 409 and "limit" in r.text


def test_profile_saves_limits(client, tmp_db):
    client.post("/profile", data={"fit_floor": "75", "daily_cap": "10"})
    assert limits.fit_floor() == 75 and limits.daily_cap() == 10
    assert client.post("/profile", data={"fit_floor": "150"}).status_code == 400
    assert client.post("/profile", data={"daily_cap": "-1"}).status_code == 400
    client.post("/profile", data={"auto_submit_shown": "1"})  # a save without the fields keeps them
    assert limits.fit_floor() == 75 and limits.daily_cap() == 10
    text = client.get("/profile").text
    assert 'name="fit_floor"' in text and 'name="daily_cap"' in text


def test_jobs_page_shows_floor_and_count(client, tmp_db):
    _applied(tmp_db, 1, datetime.now(timezone.utc))
    text = client.get("/").text
    assert "1 of 25 applications today" in text and "lowest allowed: 60" in text
