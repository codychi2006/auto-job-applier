import json
from types import SimpleNamespace

import pytest

from app import ai, claude_code, metrics
from app.ai_models import FitScore
from tests.fakeai import FakeClient

JOB = {"title": "x", "company": "y", "location": "", "description": ""}


def rows(db, table="ai_calls"):
    with db.db() as c:
        return [dict(r) for r in c.execute(f"SELECT * FROM {table} ORDER BY id" if table != "prompt_versions"
                                           else f"SELECT * FROM {table}")]


# ---- Task 1: prices, versions, call log, job tag ----
def test_cost_opus():
    assert metrics.cost_usd("claude-opus-5-5", 1_000_000, 1_000_000) == pytest.approx(24.0)


def test_cost_cache():
    assert metrics.cost_usd("claude-sonnet-5-5", 0, 0, cache_read=1_000_000) == pytest.approx(0.10)
    assert metrics.cost_usd("claude-sonnet-5-5", 0, 0, cache_write=1_000_000) == pytest.approx(2.5)


def test_cost_unknown_model_none():
    assert metrics.cost_usd("claude-3-opus", 10, 10) is None


def test_version_changes_with_text():
    a = metrics.prompt_version("Score jobs.", "", FitScore)
    assert len(a) == 8
    assert a == metrics.prompt_version("Score jobs.", "", FitScore)
    assert a != metrics.prompt_version("Score jobs well.", "", FitScore)


def test_log_call_tags_job(tmp_db):
    for _ in range(2):
        with metrics.for_job(7):
            metrics.log_call(purpose="FitScore", model="claude-opus-5-5", backend="api", version="abcd1234",
                             prompt_text="Score jobs.", usage=SimpleNamespace(input_tokens=10, output_tokens=5),
                             latency_ms=120, ok=True)
    got = rows(tmp_db)
    assert len(got) == 2 and got[0]["job_id"] == 7 and got[0]["input_tokens"] == 10 and got[0]["ok"] == 1
    assert got[0]["cost_usd"] == pytest.approx(10 * 4 / 1e6 + 5 * 20 / 1e6)
    assert len(rows(tmp_db, "prompt_versions")) == 1
    assert metrics.current_job() is None


def test_with_job_tags_in_another_call(tmp_db):
    seen = []
    metrics.with_job(3, lambda: seen.append(metrics.current_job()))()
    assert seen == [3] and metrics.current_job() is None


def test_log_call_without_db_is_silent():
    metrics.log_call(purpose="FitScore", model="m", backend="api", version="v", prompt_text="t",
                     latency_ms=1, ok=False, error="boom")  # no tables: nothing raised


# ---- Task 2: every call in ai._call is logged ----
def test_call_logged_with_usage(tmp_db):
    usage = SimpleNamespace(input_tokens=1000, output_tokens=200, cache_creation_input_tokens=0,
                            cache_read_input_tokens=500)
    fake = FakeClient(default=FitScore(score=1, reason="", missing=[]))
    orig = fake._parse
    fake.beta.messages.parse = lambda **kw: SimpleNamespace(**{**vars(orig(**kw)), "usage": usage,
                                                               "model": "claude-sonnet-5-5"})
    with metrics.for_job(5):
        ai.score_fit(JOB, "resume", client=fake)
    r = rows(tmp_db)[0]
    assert (r["purpose"], r["model"], r["backend"], r["ok"], r["job_id"]) == ("FitScore", "claude-sonnet-5-5", "api", 1, 5)
    assert (r["input_tokens"], r["output_tokens"], r["cache_read_tokens"]) == (1000, 200, 500)
    assert r["cost_usd"] == pytest.approx((1000 * 2 + 200 * 10 + 500 * 0.10) / 1e6)
    assert len(r["prompt_version"]) == 8 and r["latency_ms"] >= 0


def test_failed_call_logged(tmp_db):
    def boom(**kw):
        raise RuntimeError("network down")
    fake = FakeClient()
    fake.beta.messages.parse = boom
    with pytest.raises(RuntimeError):
        ai.score_fit(JOB, "resume", client=fake)
    r = rows(tmp_db)[0]
    assert r["ok"] == 0 and "network down" in r["error"]


def test_refusal_logged(tmp_db):
    with pytest.raises(ai.AIRefused):
        ai.score_fit(JOB, "resume", client=FakeClient(stop_reason="refusal"))
    assert rows(tmp_db)[0]["error"] == "refused"


def test_claude_code_usage_passed(tmp_db):
    out = json.dumps({"type": "result", "is_error": False, "result": "", "total_cost_usd": 0.0123,
                      "duration_ms": 4200, "structured_output": {"score": 5, "reason": "", "missing": []},
                      "usage": {"input_tokens": 30, "output_tokens": 7, "cache_read_input_tokens": 9}})
    runner = lambda args, **kw: SimpleNamespace(stdout=out, stderr="", returncode=0)
    ai.score_fit(JOB, "resume", client=claude_code.ClaudeCodeClient(runner=runner, exe="claude"))
    r = rows(tmp_db)[0]
    assert (r["backend"], r["input_tokens"], r["cache_read_tokens"], r["latency_ms"]) == ("claude_code", 30, 9, 4200)
    assert r["cost_usd"] == pytest.approx(0.0123)
