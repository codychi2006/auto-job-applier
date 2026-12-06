"""Review's "Check this page again": re-scan the tab, Claude re-reads every field (saved readings ignored), and
the new readings are saved for next time."""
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


def test_recheck_rereads_with_claude_and_saves(tmp_db):
    answers.read_field("Pick one", "text", interpreter=lambda *a: FieldMeaning(
        question="Which option?", kind="short", is_question=False, answer_type="choice"))  # an old, wrong reading
    calls = []
    def interpret(label, *a):
        calls.append(label)
        return FieldMeaning(question=f"Plain: {label}", kind="short", is_question=True, answer_type="text")
    answers.read_field("Graduation date", "text", interpreter=lambda *a: ("Graduation date", "short"))
    fake = RescanSession([ODD, NEW], [ODD, NEW, EXTRA])
    run, jid = _start(tmp_db, fake, interpret)
    assert run.slot(jid).plan.questions[0].not_question  # the saved reading was used, Claude not asked
    assert calls == []
    run.recheck(jid)
    wait_for(lambda: states(run).get(jid) == "ready")
    plan = run.slot(jid).plan
    assert fake.rescans == 1
    assert [q.text for q in plan.questions] == ["Plain: Pick one", "Plain: Graduation date", "Plain: Pronouns"]
    assert not any(q.not_question for q in plan.questions)
    assert answers.read_field("Pick one", "text").is_question is True  # saved: next time, no Claude needed


def test_recheck_needs_claude(tmp_db):
    fake = RescanSession([ODD, NEW], [ODD])
    run, jid = _start(tmp_db, fake, None)
    with pytest.raises(runner.NotReady):
        run.recheck(jid)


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


def test_recheck_route_without_claude_says_so(tmp_db):
    from fastapi.testclient import TestClient
    from app.main import app
    fake = RescanSession([NEW], [NEW])
    run, jid = _start(tmp_db, fake, None)
    r = TestClient(app).post(f"/review/{jid}/recheck", follow_redirects=False)
    assert r.status_code == 409 and "available right now" in r.text
