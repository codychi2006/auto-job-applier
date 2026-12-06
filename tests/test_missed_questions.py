"""Missed questions: Claude compares a page's text with the fields the app found; misses show on Review."""
import shutil
from pathlib import Path

import pytest

from app import ai, filler, runner
from app.ai_models import MissedQuestion, MissedQuestions
from app.filler import Field
from tests.fakeai import FakeClient
from tests.test_runner import COLOR, FakeSession, no_ai, seed, states, wait_for

FORMS = Path(__file__).parent / "fixtures" / "forms"
EXE = shutil.which("google-chrome") or shutil.which("chromium")
AUTH = "Are you authorized to work in the US?"


# ---- Task 1: Claude call and page text ----
def test_missed_questions_sends_text_and_found(tmp_db):
    out = MissedQuestions(questions=[MissedQuestion(question=AUTH, required=True)])
    fake = FakeClient(default=out)
    got = ai.missed_questions("Full name ... " + AUTH, [("Full name", "text"), ("Resume", "file")], client=fake)
    assert got == out
    sent = fake.calls[0]["messages"][0]["content"]
    assert AUTH in sent and "Full name [text]" in sent and "Resume [file]" in sent
    assert fake.calls[0]["model"] == ai.score_model()


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr(filler, "account_email", lambda: "")

    def launch(p, profile_dir):
        kw = {"executable_path": EXE} if EXE else {}
        return p.chromium.launch_persistent_context(str(tmp_path / "prof"), headless=True, **kw)
    s = filler.BrowserSession(launcher=launch)
    yield s
    s.close()
    s._thread.join(timeout=15)


def test_page_text_reads_the_form_without_values(session):
    session.open_job({"id": 1, "url": (FORMS / "missed.html").as_uri(), "apply_url": None, "apply_mode": "auto"})
    text = session.page_text(1)
    assert AUTH in text and "Full name" in text
    assert "SECRETVALUE" not in text and "Unrelated footer" not in text
    assert len(text) <= filler.QUESTION_TEXT_MAX


# ---- Task 2: the run ----
class Paged(FakeSession):
    def __init__(self, text="page text", nexts=(("final", []),), **kw):
        super().__init__(**kw)
        self.text, self.nexts, self.read = text, list(nexts), 0

    def page_text(self, job_id):
        self.read += 1
        return self.text

    def next_page(self, job_id):
        return self.nexts.pop(0) if self.nexts else ("final", [])


def _claude(monkeypatch, answers=None, exc=None):
    calls = []

    def fake(text, found):
        calls.append((text, list(found)))
        if exc:
            raise exc
        qs = (answers or [[]]).pop(0) if answers else []
        return MissedQuestions(questions=[MissedQuestion(question=q, required=r) for q, r in qs])
    monkeypatch.setattr(runner, "missed_questions", fake)
    return calls


def _run(tmp_db, fake, interpret=lambda *a: ("", "")):
    ids = seed(tmp_db, 1)

    def next_job(exclude):
        return None if ids[0] in exclude else tmp_db.get_job(ids[0])
    runner.close()
    run = runner.start_run(1, next_job, no_ai,
                           profile=lambda: {}, resume_path=lambda: None, session=lambda: fake, interpret=interpret)
    wait_for(lambda: states(run).get(ids[0]) in ("ready", "done", "error"))
    return ids[0], run


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    runner.close()


def test_missed_question_lands_on_slot(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, [[(AUTH, True)]])
    jid, run = _run(tmp_db, Paged(fields=[COLOR]))
    slot = run.slot(jid)
    assert [(m.question, m.required) for m in slot.missed] == [(AUTH, True)]
    assert calls[0][0] == "page text" and ("Favorite color", "text") in calls[0][1]


def test_found_label_echoed_back_is_dropped(tmp_db, monkeypatch):
    _claude(monkeypatch, [[("favorite color", True), (AUTH, False)]])
    jid, run = _run(tmp_db, Paged(fields=[COLOR]))
    assert [m.question for m in run.slot(jid).missed] == [AUTH]


def test_no_claude_means_no_check(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, exc=AssertionError("Claude called"))
    jid, run = _run(tmp_db, Paged(fields=[COLOR]), interpret=None)
    assert states(run)[jid] == "ready" and run.slot(jid).missed == [] and calls == []


def test_session_without_page_text_skips_check(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, exc=AssertionError("Claude called"))
    jid, run = _run(tmp_db, FakeSession(fields=[COLOR]))
    assert states(run)[jid] == "ready" and calls == []


def test_usage_limit_sets_notice_and_goes_on(tmp_db, monkeypatch):
    _claude(monkeypatch, exc=ai.AIStop("You've hit your Claude plan's usage limit."))
    jid, run = _run(tmp_db, Paged(fields=[COLOR]))
    assert states(run)[jid] == "ready" and run.slot(jid).missed == []
    assert "usage limit" in run.snapshot()["notice"]


def test_other_error_means_no_flags(tmp_db, monkeypatch):
    _claude(monkeypatch, exc=RuntimeError("boom"))
    jid, run = _run(tmp_db, Paged(fields=[COLOR]))
    assert states(run)[jid] == "ready" and run.slot(jid).missed == []


def test_missed_blocks_auto_continue(tmp_db, monkeypatch):
    from app import answers
    qid = answers.record("Favorite color", "text", "blue", "new", None)
    for _ in range(3):
        answers.record("Favorite color", "text", "blue", "confirmed", None, qid)
    _claude(monkeypatch, [[(AUTH, True)]])
    jid, run = _run(tmp_db, Paged(fields=[COLOR]))
    assert run.slot(jid).plan.questions[0].lookup.auto  # would have gone on by itself
    assert states(run)[jid] == "ready" and run.slot(jid).auto_pages == []


def test_check_runs_when_nothing_to_look_up(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, [[(AUTH, True)]])
    first = Field("#f", "First name", "text", required=True)
    jid, run = _run(tmp_db, Paged(fields=[first]))
    assert calls and [m.question for m in run.slot(jid).missed] == [AUTH]


def test_missed_from_every_page_reach_the_finished_note(tmp_db, monkeypatch):
    other = Field("#o", "Other", "text", required=True)
    _claude(monkeypatch, [[(AUTH, True)], [("Pronouns", False)]])
    jid, run = _run(tmp_db, Paged(fields=[COLOR], nexts=[("next", [other]), ("final", [])]))
    run.save_review(jid, {f"a_{jid}_0": "blue"})
    wait_for(lambda: states(run)[jid] == "ready" and run.slot(jid).page == 2)
    assert [m.question for m in run.slot(jid).missed] == ["Pronouns"]
    run.save_review(jid, {f"a_{jid}_0": "x"})
    wait_for(lambda: states(run)[jid] == "done")
    assert [m.question for m in run.slot(jid).missed_all] == [AUTH, "Pronouns"]


# ---- Task 4: a missed question is learned per site and found without Claude next time ----
def test_question_rules_round_trip(tmp_db):
    assert tmp_db.question_rules("a.com") == []
    tmp_db.save_question_rule("a.com", AUTH, True)
    tmp_db.save_question_rule("a.com", AUTH, True)  # once per wording
    assert [(r["question"], r["required"]) for r in tmp_db.question_rules("a.com")] == [(AUTH, 1)]
    assert tmp_db.question_rules("b.com") == []
    tmp_db.forget_question_rule("a.com", AUTH)
    assert tmp_db.question_rules("a.com") == []


def _open_missed(session):
    return session.open_job({"id": 1, "url": (FORMS / "missed.html").as_uri(), "apply_url": None,
                             "apply_mode": "auto"})


def test_locate_finds_button_and_input_questions(session):
    _open_missed(session)
    assert session.locate_question(1, AUTH) is not None
    assert session.locate_question(1, "Preferred pronouns") is not None
    assert session.locate_question(1, "What is your favorite animal?") is None


def test_remembered_questions_are_scanned_and_filled(session, tmp_db):
    host = filler.site_host((FORMS / "missed.html").as_uri())
    tmp_db.save_question_rule(host, AUTH, True)
    tmp_db.save_question_rule(host, "Preferred pronouns", False)
    fields = _open_missed(session)
    by = {f.label: f for f in fields}
    auth = by[AUTH]
    assert (auth.field_type, auth.options, auth.required) == ("buttons", ["Yes", "No"], True)
    assert "Preferred pronouns" in by and by["Preferred pronouns"].field_type == "text"
    plan = filler.plan_fill(fields, {}, lambda label, ftype: None)
    session.fill_job(1, plan, {auth.selector: "No", by["Preferred pronouns"].selector: "they/them"}, None)
    page = session._pages[1]
    assert session.call(lambda ctx: page.evaluate("document.body.dataset.picked")) == "No"
    assert session.call(lambda ctx: page.input_value("input.weird")) == "they/them"


class Locating(Paged):
    def __init__(self, found=(), **kw):
        super().__init__(**kw)
        self.found, self.asked = set(found), []

    def locate_question(self, job_id, question):
        self.asked.append(question)
        return "jobs.x.com" if question in self.found else None


def test_located_misses_become_site_rules(tmp_db, monkeypatch):
    _claude(monkeypatch, [[(AUTH, True), ("Pronouns", False)]])
    fake = Locating(found={AUTH}, fields=[COLOR])
    jid, run = _run(tmp_db, fake)
    assert fake.asked == [AUTH, "Pronouns"]
    assert [r["question"] for r in tmp_db.question_rules("jobs.x.com")] == [AUTH]
    assert run.slot(jid).learned == [AUTH]


def test_check_missed_can_be_called_again(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, [[], [(AUTH, True)]])
    jid, run = _run(tmp_db, Paged(fields=[COLOR]))
    assert run.slot(jid).missed == []
    got = run.check_missed(jid)
    assert [m.question for m in got] == [AUTH] == [m.question for m in run.slot(jid).missed]
    assert len(calls) == 2


# ---- Task 3: Review ----
def test_review_lists_missed_questions(tmp_db, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    _claude(monkeypatch, [[(AUTH, True), ("Pronouns", False)]])
    fake = Locating(found={AUTH}, fields=[COLOR])
    jid, run = _run(tmp_db, fake)
    text = TestClient(app).get(f"/review/{jid}").text
    assert text.count("by itself next time") == 1
    assert "couldn&#39;t find these questions" in text or "couldn't find these questions" in text
    assert AUTH in text and "Pronouns" in text and "(required)" in text


def test_profile_lists_learned_questions_with_forget(tmp_db):
    from fastapi.testclient import TestClient
    from app.main import app
    tmp_db.save_question_rule("jobs.x.com", AUTH, True)
    c = TestClient(app)
    text = c.get("/profile").text
    assert "Questions its scan missed on a site" in text and AUTH in text and "jobs.x.com" in text
    c.post("/question-rules/forget", data={"host": "jobs.x.com", "question": AUTH})
    assert tmp_db.question_rules("jobs.x.com") == []


def test_rescan_keeps_remembered_questions(session, tmp_db):
    host = filler.site_host((FORMS / "missed.html").as_uri())
    _open_missed(session)
    tmp_db.save_question_rule(host, AUTH, True)
    assert AUTH in [f.label for f in session.rescan(1)]


# ---- a page Claude already read is not read again ----
def test_checked_page_not_read_again(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, [[], []])
    _run(tmp_db, Paged(fields=[COLOR]))
    _run(tmp_db, Paged(fields=[COLOR]))
    assert len(calls) == 1


def test_learned_miss_page_not_read_again(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, [[(AUTH, True)], []])
    _run(tmp_db, Locating(found={AUTH}, fields=[COLOR]))
    _run(tmp_db, Locating(found={AUTH}, fields=[COLOR]))
    assert len(calls) == 1


def test_unlocated_miss_is_checked_again(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, [[("Pronouns", False)], [("Pronouns", False)]])
    _run(tmp_db, Locating(fields=[COLOR]))
    jid, run = _run(tmp_db, Locating(fields=[COLOR]))
    assert len(calls) == 2 and [m.question for m in run.slot(jid).missed] == ["Pronouns"]


def test_check_again_reads_a_checked_page(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, [[], [(AUTH, True)]])
    jid, run = _run(tmp_db, Paged(fields=[COLOR]))
    assert [m.question for m in run.check_missed(jid)] == [AUTH] and len(calls) == 2


def test_other_fields_are_read(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, [[], []])
    _run(tmp_db, Paged(fields=[COLOR]))
    _run(tmp_db, Paged(fields=[COLOR, Field("#n", "Full name", "text")]))
    assert len(calls) == 2
