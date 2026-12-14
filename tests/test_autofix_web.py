import time

import pytest
from fastapi.testclient import TestClient

from app import autofix, failures, runner
from tests.conftest import make_job


def wait_for(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    raise AssertionError("condition not reached")


@pytest.fixture
def started(tmp_db, monkeypatch):
    calls = []

    def fake_diagnose(fid, run=None):
        calls.append(fid)
        failures.set_status(fid, "fix_ready", summary="fixed", pr_url="https://github.com/x/y/pull/7")
        return "fix_ready"
    monkeypatch.setattr(autofix, "diagnose", fake_diagnose)
    monkeypatch.setattr(autofix, "setup_problems_cached", lambda run=None: [])
    monkeypatch.setattr(failures, "ON_CAPTURE", [autofix.on_capture])
    tmp_db.upsert_job(make_job())
    return calls


@pytest.fixture
def client(tmp_db):
    from app.main import app
    return TestClient(app)


def test_auto_starts_once_per_signature(started):
    a = failures.capture(1, "Couldn't read the page: x", host="a.com", fingerprint="fp", auto=True)
    b = failures.capture(1, "Couldn't read the page: x", host="a.com", fingerprint="fp", auto=True)
    wait_for(lambda: started == [a])
    time.sleep(0.1)
    assert started == [a] and failures.get(b)["status"] == "new"


def test_auto_respects_cap_and_off(started, tmp_db):
    tmp_db.set_setting("autofix_cap", "1")
    a = failures.capture(1, "Couldn't read the page: x", host="a.com", auto=True)
    failures.capture(1, "Couldn't read the page: y", host="b.com", auto=True)
    wait_for(lambda: started == [a])
    time.sleep(0.1)
    assert started == [a]
    tmp_db.set_setting("autofix_cap", "5")
    tmp_db.set_setting("autofix_auto", "0")
    failures.capture(1, "Couldn't read the page: z", host="c.com", auto=True)
    time.sleep(0.1)
    assert started == [a]


def test_auto_skips_not_a_bug(started):
    failures.capture(1, runner.POSTING_CLOSED, host="a.com", auto=True)
    time.sleep(0.1)
    assert started == []


def test_manual_ignores_cap(started, tmp_db, client):
    tmp_db.set_setting("autofix_cap", "0")
    fid = failures.capture(1, "Couldn't read the page: x", host="a.com", auto=True)
    time.sleep(0.1)
    assert started == []
    r = client.post(f"/failures/{fid}/diagnose", follow_redirects=False)
    assert r.status_code == 303
    wait_for(lambda: started == [fid])


def test_usage_limit_pauses_today(started, tmp_db, monkeypatch):
    def limited(fid, run=None):
        started.append(fid)
        failures.set_status(fid, "couldnt_fix", summary="You've hit your Claude plan's usage limit. Try again later.")
        return "couldnt_fix"
    monkeypatch.setattr(autofix, "diagnose", limited)
    a = failures.capture(1, "Couldn't read the page: x", host="a.com", auto=True)
    wait_for(lambda: started == [a])
    wait_for(lambda: autofix.paused_today())
    failures.capture(1, "Couldn't read the page: y", host="b.com", auto=True)
    time.sleep(0.1)
    assert started == [a]


def test_fixes_page_lists_status_and_pr_link(started, client):
    fid = failures.capture(1, "Couldn't read the page: x", host="a.com", auto=True)
    wait_for(lambda: failures.get(fid)["status"] == "fix_ready")
    r = client.get("/fixes")
    assert r.status_code == 200 and "https://github.com/x/y/pull/7" in r.text and "a.com" in r.text
    assert "Fixes (1)" in client.get("/").text


def test_setup_problem_blocks_diagnose(started, client, monkeypatch):
    monkeypatch.setattr(autofix, "setup_problems_cached", lambda run=None: ["gh isn't signed in to GitHub."])
    fid = failures.capture(1, "Couldn't read the page: x", host="a.com")
    assert "gh isn&#39;t signed in" in client.get("/fixes").text or "gh isn't signed in" in client.get("/fixes").text
    r = client.post(f"/failures/{fid}/diagnose")
    assert r.status_code == 409 and started == []


def test_job_diagnose_with_note_captures_when_none(started, client, tmp_db):
    jid = tmp_db.list_jobs()[0]["id"]
    tmp_db.update_job(jid, prep_error="Couldn't find the application form on the job page.")
    r = client.post(f"/jobs/{jid}/diagnose", data={"note": "it never clicked Apply"}, follow_redirects=False)
    assert r.status_code == 303
    row = failures.latest_for_job(jid)
    assert row["note"] == "it never clicked Apply" and "application form" in row["message"]
    wait_for(lambda: started == [row["id"]])


def test_mark_failed_captures_with_note(started, client, tmp_db):
    jid = tmp_db.list_jobs()[0]["id"]
    client.post(f"/jobs/{jid}/mark-failed", data={"note": "it was still on the posting"})
    row = failures.latest_for_job(jid)
    assert row["note"] == "it was still on the posting" and row["auto"] == 0
    time.sleep(0.1)
    assert started == []  # C presses Diagnose and fix for these


def test_job_page_shows_failure_status(started, client, tmp_db):
    jid = tmp_db.list_jobs()[0]["id"]
    fid = failures.capture(jid, "Couldn't read the page: x", host="a.com", auto=True)
    wait_for(lambda: failures.get(fid)["status"] == "fix_ready")
    text = client.get(f"/jobs/{jid}").text
    assert "Diagnose and fix" in text and "https://github.com/x/y/pull/7" in text


def test_profile_saves_autofix_settings(client, tmp_db):
    client.post("/profile", data={"autofix_auto_shown": "1", "autofix_cap": "5"})
    assert tmp_db.get_setting("autofix_auto", "1") == "0" and tmp_db.get_setting("autofix_cap", "3") == "5"
    assert client.post("/profile", data={"autofix_cap": "21"}).status_code == 400


def test_capture_hook_doesnt_wait_for_setup_check(started, monkeypatch):
    def slow(run=None):
        time.sleep(1.0)
        return []
    monkeypatch.setattr(autofix, "setup_problems_cached", slow)
    t = time.time()
    failures.capture(1, "Couldn't read the page: x", host="a.com", auto=True)
    assert time.time() - t < 0.5


def test_update_refused_while_diagnosing(started, client, monkeypatch):
    from app import selfupdate
    monkeypatch.setattr(autofix, "busy", lambda: True)
    called = []
    monkeypatch.setattr(selfupdate, "update", lambda run=None, busy=False: called.append(busy) or "Wait")
    client.post("/app/update")
    assert called == [True]
