"""Review shows Claude's guesses, doubts and rule changes; Profile lists rule exceptions."""
import pytest
from fastapi.testclient import TestClient

from app import answers, rules, runner
from app.ai_models import Disagree, PageRead
from tests.test_read_page_run import COLOR, HOST, Mapped, _claude, _run, sponsor


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    runner.close()


def _client():
    from app.main import app
    return TestClient(app)


def test_review_shows_guess(tmp_db, monkeypatch):
    _claude(monkeypatch, [PageRead(items=[sponsor("Yes", "guess")], disagree=[])])
    jid, run = _run(tmp_db, Mapped(fields=[COLOR]))
    text = _client().get(f"/review/{jid}").text
    assert "Claude&#39;s guess" in text or "Claude's guess" in text
    assert "assumed" in text and "found by Claude" in text


def test_review_shows_claude_note_with_use_button(tmp_db, monkeypatch):
    answers.record("Favorite color", "text", "blue", "new", None)
    d = Disagree(control="c1", about="value", better="green", better_kind="value", scope="this_question_on_site",
                 reason="the posting asks about the logo")
    _claude(monkeypatch, [PageRead(items=[], disagree=[d])])
    jid, run = _run(tmp_db, Mapped(fields=[COLOR]))
    text = _client().get(f"/review/{jid}").text
    assert "Claude thinks: green" in text and "the posting asks about the logo" in text
    assert "Use Claude&#39;s answer" in text or "Use Claude's answer" in text


def test_review_shows_changed_rule(tmp_db, monkeypatch):
    from app.filler import Field
    from app.pagemap import MapControl
    colour = Field("#c", "Favorite color", "select", required=True, options=["blue", "green"])
    rules.save_exception(HOST, "Favorite color", "choice_match", "green", "value", "x")
    d = Disagree(control="c1", about="match", better="blue", better_kind="value", scope="this_question_on_site",
                 reason="matches the logo")
    _claude(monkeypatch, [PageRead(items=[], disagree=[d])])
    jid, run = _run(tmp_db, Mapped(controls=[MapControl(id="c1", kind="select", label="Favorite color",
                                                        options=["blue", "green"])], fields=[colour]))
    text = _client().get(f"/review/{jid}").text
    assert "Claude changed a rule: matches the logo" in text


def test_profile_lists_exceptions_with_forget(tmp_db):
    rules.save_exception("jobs.x.com", "Phone Extension", "profile_map", "", "skip", "not the phone number")
    c = _client()
    text = c.get("/profile").text
    assert "Claude&#39;s narrower rules" in text or "Claude's narrower rules" in text
    assert "Phone Extension" in text and "not the phone number" in text and "jobs.x.com" in text
    ex = rules.exceptions()[0]
    c.post("/learned/forget-exception", data={"host": ex["host"], "question_norm": ex["question_norm"],
                                              "rule_kind": ex["rule_kind"]})
    assert rules.exceptions() == []


def test_review_says_when_followups_kept_coming(tmp_db, monkeypatch):
    from tests.test_read_page_run import _c, _fill
    _claude(monkeypatch, [PageRead(items=[sponsor()], disagree=[]), _fill(3), _fill(4), _fill(5)])
    fake = Mapped(fields=[COLOR], grow=[_c(3), _c(4), _c(5), _c(6)], grow_on_prefill=False)
    jid, run = _run(tmp_db, fake)
    from tests.test_runner import wait_for, states
    wait_for(lambda: states(run)[jid] == "ready" and run.slot(jid).read_cut)
    assert "More questions kept appearing" in _client().get(f"/review/{jid}").text
