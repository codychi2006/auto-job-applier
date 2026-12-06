"""Review's "Check this page again": a normal retry first (scan again, plan like a fresh page). Only when that finds
the page unchanged does Claude re-read every field (saved readings ignored); its readings are saved for next time."""
import pytest

from app import answers, filler, runner
from app.ai_models import FieldMeaning
from app.filler import Field
from tests.test_runner import FakeSession, no_ai, seed, states, wait_for

ODD = Field("#o", "Pick one", "text", required=True)
NEW = Field("#n", "Graduation date", "text", required=True)
EXTRA = Field("#p", "Pronouns", "text")


class RescanSession(FakeSession):
    def __init__(self, fields, later):
        super().__init__(fields=fields)
        self.later, self.rescans = later, 0

    def rescan(self, job_id):
        self.rescans += 1
        return list(self.later)


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    runner.close()
    filler.set_choice_picker(None)


def _start(db, fake, interpret):
    ids = seed(db, 1)
    runner.close()
    run = runner.start_run(1, lambda ex: None if ids[0] in ex else db.get_job(ids[0]), no_ai, profile=lambda: {},
                           resume_path=lambda: None, session=lambda: fake, interpret=interpret)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    return run, ids[0]


def _wrong_reading_and_counter():
    answers.read_field("Pick one", "text", interpreter=lambda *a: FieldMeaning(
        question="Which option?", kind="short", is_question=False, answer_type="choice"))  # an old, wrong reading
    answers.read_field("Graduation date", "text", interpreter=lambda *a: ("Graduation date", "short"))
    answers.read_field("Pronouns", "text", interpreter=lambda *a: ("Pronouns", "short"))
    calls = []
    def interpret(label, *a):
        calls.append(label)
        return FieldMeaning(question=f"Plain: {label}", kind="short", is_question=True, answer_type="text")
    return calls, interpret


def test_recheck_normal_retry_first_when_page_changed(tmp_db):
    calls, interpret = _wrong_reading_and_counter()
    fake = RescanSession([ODD, NEW], [ODD, NEW, EXTRA])
    run, jid = _start(tmp_db, fake, interpret)
    run.recheck(jid)
    wait_for(lambda: states(run).get(jid) == "ready")
    slot = run.slot(jid)
    assert fake.rescans == 1 and calls == []  # saved readings used, no Claude re-read
    assert [q.field.label for q in slot.plan.questions] == ["Pick one", "Graduation date", "Pronouns"]
    assert slot.plan.questions[0].not_question
    assert slot.recheck_note == "Found 1 new question on a normal retry."


def test_recheck_claude_rereads_when_retry_finds_nothing_new(tmp_db):
    calls, interpret = _wrong_reading_and_counter()
    fake = RescanSession([ODD, NEW], [ODD, NEW])
    run, jid = _start(tmp_db, fake, interpret)
    run.recheck(jid)
    wait_for(lambda: states(run).get(jid) == "ready")
    slot = run.slot(jid)
    assert sorted(calls) == ["Graduation date", "Pick one"]
    assert [q.text for q in slot.plan.questions] == ["Plain: Pick one", "Plain: Graduation date"]
    assert answers.read_field("Pick one", "text").is_question is True  # saved: next time, no Claude needed
    assert slot.recheck_note == "Nothing new on a normal retry, so Claude re-read the page."


def test_recheck_without_claude_still_retries(tmp_db):
    fake = RescanSession([NEW], [NEW, EXTRA])
    run, jid = _start(tmp_db, fake, None)
    run.recheck(jid)
    wait_for(lambda: states(run).get(jid) == "ready")
    assert len(run.slot(jid).plan.questions) == 2


def test_recheck_without_claude_and_nothing_new_says_so(tmp_db):
    fake = RescanSession([NEW], [NEW])
    run, jid = _start(tmp_db, fake, None)
    run.recheck(jid)
    wait_for(lambda: states(run).get(jid) == "ready")
    assert "Claude isn't available" in run.slot(jid).recheck_note


def test_recheck_only_on_a_ready_form(tmp_db):
    fake = RescanSession([NEW], [NEW])
    run, jid = _start(tmp_db, fake, lambda *a: FieldMeaning(question="Q", kind="short"))
    run.drop(jid)
    with pytest.raises(runner.NotReady):
        run.recheck(jid)


def test_read_field_force_ignores_saved_reading(tmp_db):
    answers.read_field("Pick one", "text", interpreter=lambda *a: ("Old", "short"))
    r = answers.read_field("Pick one", "text", interpreter=lambda *a: ("New", "short"), force=True)
    assert r.question == "New" and answers.read_field("Pick one", "text").question == "New"


def test_recheck_route_and_button(tmp_db):
    from fastapi.testclient import TestClient
    from app.main import app
    fake = RescanSession([NEW], [NEW])
    run, jid = _start(tmp_db, fake, lambda *a: FieldMeaning(question="When do you graduate?", kind="short"))
    client = TestClient(app)
    html = client.get(f"/review/{jid}").text
    assert f'formaction="/review/{jid}/recheck"' in html and "Check this page again" in html
    r = client.post(f"/review/{jid}/recheck", follow_redirects=False)
    assert r.status_code in (302, 303) and fake.rescans == 1
    wait_for(lambda: states(run).get(jid) == "ready")
    assert "Claude re-read the page" in client.get(f"/review/{jid}").text


