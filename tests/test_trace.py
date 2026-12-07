"""The trace log: page decisions in data/trace.log, without query strings or typed values."""
import json

import pytest

from app import filler, runner, trace
from app.ai_models import PageVerdict
from tests.test_replay_loop import GATE, SIGN_IN, Replay, _claude, _start
from tests.test_runner import states, wait_for


@pytest.fixture
def logdir(tmp_path, monkeypatch):
    monkeypatch.setattr(trace, "data_dir", lambda: tmp_path)
    return tmp_path


def events(logdir):
    p = logdir / "trace.log"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def test_log_writes_json_lines_and_strips_query(logdir):
    trace.log("open", url=trace.clean_url("https://x.com/apply?token=secret#frag"), job=3)
    (e,) = events(logdir)
    assert e["event"] == "open" and e["url"] == "https://x.com/apply" and e["job"] == 3 and "secret" not in str(e)


def test_page_summary_has_labels_not_values():
    snap = dict(GATE, text="typed secret here")
    got = trace.page(snap)
    assert got["heading"] == GATE["headings"][0] and got["buttons"] == GATE["buttons"]
    assert "typed secret" not in json.dumps(got)


def test_log_is_cut_back_when_too_big(logdir, monkeypatch):
    monkeypatch.setattr(trace, "MAX_BYTES", 2000)
    for i in range(100):
        trace.log("x", i=i)
    assert (logdir / "trace.log").stat().st_size <= 2000 + 200
    assert events(logdir)[-1]["i"] == 99


def test_log_never_raises(monkeypatch):
    monkeypatch.setattr(trace, "data_dir", lambda: (_ for _ in ()).throw(OSError("disk")))
    trace.log("x")


def test_run_logs_replay_and_assist_decisions(tmp_db, monkeypatch, logdir):
    monkeypatch.setattr(filler, "known_passwords", lambda host: ["pw"])
    _claude(monkeypatch, PageVerdict(kind="sign_in", action="sign_in", note="Sign-in page"))
    fake = Replay(after=SIGN_IN)
    jid, run = _start(tmp_db, fake)
    wait_for(lambda: states(run).get(jid) == "ready")
    names = [e["event"] for e in events(logdir)]
    for want in ("open.result", "assist.page", "assist.told_steps", "assist.claude", "assist.acted", "plan"):
        assert want in names, (want, names)
    told = next(e for e in events(logdir) if e["event"] == "assist.told_steps")
    assert told["outcome"] == "unknown" and told["moved"] is True and told["job"] == jid


def test_trace_log_downloads_and_profile_links_it(tmp_db, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    trace.log("open", job=1)
    with TestClient(app) as c:
        r = c.get("/trace.log")
        assert r.status_code == 200 and '"event": "open"' in r.text and "attachment" in r.headers["content-disposition"]
        assert 'href="/trace.log"' in c.get("/profile").text
