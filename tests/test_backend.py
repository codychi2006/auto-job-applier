from fastapi.testclient import TestClient

from app import ai, claude_code
from app.ai_models import FitScore
from tests.fakeai import FakeClient


def test_auto_prefers_claude_code(tmp_db, monkeypatch):
    monkeypatch.setattr(claude_code, "find_claude", lambda: "/bin/claude")
    assert isinstance(ai.get_client(), claude_code.ClaudeCodeClient)
    assert ai.backend_name() == "Claude Code"


def test_auto_falls_back_to_api(tmp_db, monkeypatch):
    monkeypatch.setattr(claude_code, "find_claude", lambda: None)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert not isinstance(ai.get_client(), claude_code.ClaudeCodeClient)
    assert ai.backend_name() == "API key"


def test_explicit_api(tmp_db, monkeypatch):
    monkeypatch.setattr(claude_code, "find_claude", lambda: "/bin/claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    tmp_db.set_setting("claude_connection", "api")
    assert ai.backend_name() == "API key"


def test_explicit_claude_code(tmp_db, monkeypatch):
    monkeypatch.setattr(claude_code, "find_claude", lambda: None)
    tmp_db.set_setting("claude_connection", "claude_code")
    assert isinstance(ai.get_client(), claude_code.ClaudeCodeClient)


def test_writing_uses_writing_model_and_scoring_uses_score_model(tmp_db):
    tmp_db.set_setting("writing_model", "claude-sonnet-5-5")
    fake = FakeClient(default=FitScore(score=1, reason="", missing=[]))
    ai.score_fit({"title": "x", "company": "y", "location": "", "description": ""}, "resume", client=fake)
    assert fake.calls[-1]["model"] == "claude-sonnet-5-5"  # score_model default
    from app.ai_models import CoverLetter
    fake2 = FakeClient(default=CoverLetter(text="hi"))
    tmp_db.set_setting("writing_model", "claude-opus-5-5")
    ai.cover_letter({"title": "x", "company": "y", "location": "", "description": ""}, "r", [], {}, client=fake2)
    assert fake2.calls[-1]["model"] == "claude-opus-5-5"


def test_test_connection_reports_backend(tmp_db, monkeypatch):
    from app.ai_models import ConnectionCheck
    monkeypatch.setattr(ai, "get_client", lambda: FakeClient(default=ConnectionCheck(ok=True)))
    monkeypatch.setattr(ai, "backend_name", lambda: "Claude Code")
    assert "Working" in ai.test_connection() and "Claude Code" in ai.test_connection()


def test_profile_saves_connection_settings(tmp_db):
    from app.main import app
    TestClient(app).post("/profile", data={"claude_connection": "claude_code", "score_model": "claude-haiku-5-5",
                                           "writing_model": "claude-sonnet-5-5"})
    assert tmp_db.get_setting("claude_connection", "") == "claude_code"
    assert tmp_db.get_setting("score_model", "") == "claude-haiku-5-5"
    assert tmp_db.get_setting("writing_model", "") == "claude-sonnet-5-5"


def test_profile_rejects_unknown_model(tmp_db):
    from app.main import app
    r = TestClient(app).post("/profile", data={"score_model": "gpt-9"})
    assert r.status_code == 400 and tmp_db.get_setting("score_model", "default") == "default"


def test_profile_page_shows_connection(tmp_db):
    from app.main import app
    t = TestClient(app).get("/profile").text
    assert "Claude connection" in t and "Test connection" in t
