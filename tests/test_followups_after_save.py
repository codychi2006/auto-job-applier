"""Answering a question on Review can show another (Greenhouse: "Are you Hispanic/Latino?" -> "Please identify your
race"). After Save fills the page, the page is mapped again: a revealed question the rules know is filled, one they
don't brings the page back to Review instead of moving on with it empty."""
import pytest

from app import answers, rules, runner
from app.pagemap import MapControl
from tests.test_read_page_run import COLOR_C, HOST, Mapped, _claude, _run, _saved
from tests.test_runner import COLOR, states, wait_for

RACE = MapControl(id="c9", kind="text", label="Please identify your race", required=True)


class RevealsOnSave(Mapped):
    """Typing C's answers on Save shows a question that wasn't there before."""
    def __init__(self, reveal=(RACE,), **kw):
        super().__init__(controls=[COLOR_C], fields=[COLOR], **kw)
        self.reveal = list(reveal)
        self.nexts = 0

    def fill_job(self, job_id, plan, values, resume_path, cover=None, drafted=None):
        super().fill_job(job_id, plan, values, resume_path, cover, drafted)
        self.controls.extend(self.reveal)
        self.reveal = []

    def next_page(self, job_id):
        self.nexts += 1
        return ("final", [])


@pytest.fixture(autouse=True)
def _known_page(tmp_db, monkeypatch):
    rules.mark_read(HOST, "s1")  # the page as it comes up: no Claude read before Review
    yield
    runner.close()


def _ready(tmp_db, monkeypatch, fake):
    _claude(monkeypatch, exc=AssertionError("Claude called"))
    jid, run = _run(tmp_db, fake)
    wait_for(lambda: states(run).get(jid) == "ready")
    i = next(n for n, q in enumerate(run.slot(jid).plan.questions) if q.field.selector == COLOR.selector)
    return jid, run, {f"a_{jid}_{i}": "blue"}


def test_question_revealed_on_save_is_filled_from_saved_answer(tmp_db, monkeypatch):
    _saved("Please identify your race", "Asian")
    fake = RevealsOnSave()
    jid, run, form = _ready(tmp_db, monkeypatch, fake)
    run.save_review(jid, form)
    assert {'[data-aja-id="c9"]': "Asian"} in fake.more
    wait_for(lambda: fake.nexts == 1)  # then the page moves on as before


def test_question_revealed_on_save_without_answer_comes_back_to_review(tmp_db, monkeypatch):
    fake = RevealsOnSave()
    jid, run, form = _ready(tmp_db, monkeypatch, fake)
    run.save_review(jid, form)
    slot = run.slot(jid)
    assert states(run)[jid] == "ready" and fake.nexts == 0
    assert any(q.field.label == "Please identify your race" for q in slot.plan.questions)
    assert any("Please identify your race" in p for p in slot.problems)


def test_save_without_new_questions_moves_on(tmp_db, monkeypatch):
    fake = RevealsOnSave(reveal=())
    jid, run, form = _ready(tmp_db, monkeypatch, fake)
    run.save_review(jid, form)
    wait_for(lambda: fake.nexts == 1)
    assert fake.more == []
