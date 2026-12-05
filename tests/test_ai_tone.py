import time

import pytest
from fastapi.testclient import TestClient

from app import ai
from tests.fakeai import FakeClient

RESUME = "Spearheaded synergistic cross-functional initiatives.\nBuilt a Flask app used by 40 students."


def _tone(**kw):
    from app.ai_models import AiTone, ToneFlag
    base = {"level": "medium", "why": "Some buzzwords.",
            "flags": [ToneFlag(line="Spearheaded synergistic cross-functional initiatives.",
                               tell="Buzzword stack with no result", rewrite="Led a 3-person team project.")]}
    base.update(kw)
    return AiTone(**base)


def test_ai_tone_calls_claude_with_resume_and_honesty(tmp_db):
    fake = FakeClient(default=_tone())
    out = ai.ai_tone(RESUME, client=fake)
    assert out.level == "medium" and out.flags[0].tell.startswith("Buzzword")
    kw = fake.calls[0]
    system = " ".join(b["text"] for b in kw["system"])
    assert RESUME in system or RESUME in kw["messages"][0]["content"]
    assert ai.HONESTY in system
    assert kw["output_format"].__name__ == "AiTone"


def test_latest_feedback_for_resume(tmp_db):
    a = tmp_db.add_resume("a.txt", "a", "A")
    b = tmp_db.add_resume("b.txt", "b", "B")
    tmp_db.save_feedback("ai_tone", {"level": "low"}, resume_id=a)
    tmp_db.save_feedback("ai_tone", {"level": "high"}, resume_id=b)
    assert tmp_db.latest_feedback_for_resume("ai_tone", a) == {"level": "low"}
    assert tmp_db.latest_feedback_for_resume("ai_tone", b) == {"level": "high"}
    assert tmp_db.latest_feedback_for_resume("ai_tone", 999) is None


def test_replace_resume_clears_ai_tone(tmp_db):
    a = tmp_db.add_resume("a.txt", "a", "A")
    tmp_db.save_feedback("ai_tone", {"level": "low"}, resume_id=a)
    tmp_db.replace_resume_file(a, "a2.txt", "a2", "A2")
    assert tmp_db.latest_feedback_for_resume("ai_tone", a) is None


@pytest.fixture
def client(tmp_db):
    from app.main import app
    return TestClient(app)


def _card(level="medium", flags=None):
    return {"level": level, "why": "Some buzzwords.", "flags": flags if flags is not None else
            [{"line": "Spearheaded synergy.", "tell": "Buzzword stack", "rewrite": "Led a 3-person project."}]}


def test_resumes_page_shows_tone_for_default_only(client, tmp_db):
    a = tmp_db.add_resume("a.txt", "a", "A")  # first upload is default
    b = tmp_db.add_resume("b.txt", "b", "B")
    tmp_db.save_feedback("ai_tone", _card(flags=[{"line": "ONLY-B", "tell": "t", "rewrite": "r"}]), resume_id=b)
    t = client.get("/resumes").text
    assert "Check AI tone" in t and "ONLY-B" not in t
    tmp_db.set_default_resume(b)
    t = client.get("/resumes").text
    assert "ONLY-B" in t and "AI detectors are unreliable" in t


def test_tone_card_empty_flags(client, tmp_db):
    a = tmp_db.add_resume("a.txt", "a", "A")
    tmp_db.save_feedback("ai_tone", _card(level="low", flags=[]), resume_id=a)
    t = client.get("/resumes").text
    assert "Nothing flagged" in t and "low" in t.lower()


def test_ai_tone_route_saves_result(client, tmp_db, monkeypatch):
    a = tmp_db.add_resume("a.txt", "a", RESUME)
    seen = {}

    def fake_tone(text, client=None):
        seen["text"] = text
        return _tone()
    monkeypatch.setattr(ai, "ai_tone", fake_tone)
    client.post("/resumes/ai-tone", follow_redirects=False)
    for _ in range(100):
        if tmp_db.latest_feedback_for_resume("ai_tone", a):
            break
        time.sleep(0.02)
    assert seen["text"] == RESUME
    assert tmp_db.latest_feedback_for_resume("ai_tone", a)["level"] == "medium"


def test_ai_tone_route_needs_resume(client, tmp_db):
    assert client.post("/resumes/ai-tone", follow_redirects=False).status_code == 400


def test_check_finished_after_replace_is_not_saved(client, tmp_db, monkeypatch):
    a = tmp_db.add_resume("a.txt", "a", RESUME)
    done = {}

    def slow_tone(text, client=None):
        tmp_db.replace_resume_file(a, "new.txt", "new", "Totally new resume")
        done["yes"] = True
        return _tone()
    monkeypatch.setattr(ai, "ai_tone", slow_tone)
    client.post("/resumes/ai-tone", follow_redirects=False)
    from app.main import TASKS
    for _ in range(100):
        if done and not TASKS.get("ai_tone", {}).get("running"):
            break
        time.sleep(0.02)
    assert tmp_db.latest_feedback_for_resume("ai_tone", a) is None
    assert "run it again" in TASKS["ai_tone"]["message"]
