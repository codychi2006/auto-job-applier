import json

from app import failures, runner, trace
from tests.conftest import make_job
from tests.test_runner import FakeSession, make_run, seed, wait_for


def test_signature_ignores_numbers_and_quotes():
    a = failures.signature("a.com", "fp", "Couldn't find “Job 12” on page 3")
    b = failures.signature("a.com", "fp", "Couldn't find “Other 7” on page 4")
    assert a == b
    assert a != failures.signature("b.com", "fp", "Couldn't find “Job 12” on page 3")


def _log(**kw):
    with open(trace.path(), "a", encoding="utf-8") as f:
        f.write(json.dumps(kw) + "\n")


def test_capture_writes_row_and_evidence(tmp_db):
    _log(event="open", job=5)
    _log(event="open", job=5)
    _log(event="next", job=6)
    _log(event="worker.error", error="x")
    _log(event="next", job=5)
    fid = failures.capture(5, "boom", host="a.com", fingerprint="fp", html="<p>x</p>")
    row = failures.get(fid)
    assert row["status"] == "new" and row["host"] == "a.com" and row["job_id"] == 5
    lines = (failures.evidence_dir(fid) / "trace.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(l).get("job") for l in lines] == [5, None, 5]  # from the last open, job 6 left out
    assert (failures.evidence_dir(fid) / "page.html").read_text(encoding="utf-8") == "<p>x</p>"
    assert json.loads((failures.evidence_dir(fid) / "failure.json").read_text())["message"] == "boom"
    assert failures.latest_for_job(5)["id"] == fid


def test_capture_never_raises(tmp_db, monkeypatch):
    def broken():
        raise RuntimeError("db gone")
    monkeypatch.setattr(failures.db, "db", broken)
    assert failures.capture(1, "x") is None


def test_capture_calls_hooks(tmp_db, monkeypatch):
    seen = []
    monkeypatch.setattr(failures, "ON_CAPTURE", [seen.append])
    fid = failures.capture(1, "x", auto=True)
    assert seen == [fid]
    failures.capture(1, "y", auto=False)
    assert seen == [fid]  # C's own captures (Mark as failed) don't start anything by themselves


def test_not_a_bug_messages():
    assert failures.not_a_bug_message(runner.POSTING_CLOSED)
    assert failures.not_a_bug_message(runner.SITE_BLOCKED)
    assert failures.not_a_bug_message("You've hit your Claude plan's usage limit. Try again later.")
    assert not failures.not_a_bug_message("Couldn't read the page: x")


def test_diagnosed_once_started(tmp_db):
    fid = failures.capture(1, "x", host="a.com", fingerprint="fp")
    sig = failures.get(fid)["signature"]
    assert not failures.diagnosed(sig)
    failures.set_status(fid, "waiting")
    assert failures.diagnosed(sig)


class HtmlSession(FakeSession):
    def snapshot_page(self, job_id):
        return {"host": "a.com", "path": "/apply", "headings": ["Apply"], "buttons": [], "inputs": []}

    def page_html(self, job_id):
        return "<html>page</html>"


def test_runner_fail_captures(tmp_db, monkeypatch):
    monkeypatch.setattr(failures, "ON_CAPTURE", [])
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, HtmlSession(fail={"0"}))
    wait_for(lambda: failures.latest_for_job(ids[0]) is not None)
    row = failures.latest_for_job(ids[0])
    assert row["host"] == "a.com" and "didn't load" in row["message"] and row["auto"] == 1
    assert (failures.evidence_dir(row["id"]) / "page.html").read_text(encoding="utf-8") == "<html>page</html>"
    runner.close()
