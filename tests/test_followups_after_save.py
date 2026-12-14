"""Answering a question on Review can show another (Greenhouse: "Are you Hispanic/Latino?" -> "Please identify your
race"). After Save fills the page, the page is mapped again: a revealed question the rules know is filled, one they
don't brings the page back to Review instead of moving on with it empty."""
import pytest

from app import answers, rules, runner
from app.pagemap import MapControl
from app.ai_models import PageRead, ReadItem
from tests.test_read_page_run import COLOR_C, HOST, Mapped, _c, _claude, _fill, _run, _saved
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
    run._no_ai = True  # no Claude in this run: the rules alone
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


class GrowsAfterSave(RevealsOnSave):
    """Save reveals the first wave; each fill_more after that reveals the next."""
    def __init__(self, waves=(), **kw):
        super().__init__(**kw)
        self.waves = list(waves)

    def fill_more(self, job_id, plan, values):
        self.more.append(dict(values))
        if self.waves:
            self.controls.append(self.waves.pop(0))
        return []


def _race(value="Asian"):
    return PageRead(items=[ReadItem(question="Please identify your race", controls=["c9"], do="type", value=value,
                                    source="guess")], disagree=[])


def test_question_revealed_on_save_is_filled_by_claude_then_reviewed(tmp_db, monkeypatch):
    fake = RevealsOnSave()
    jid, run, form = _ready(tmp_db, monkeypatch, fake)
    calls = _claude(monkeypatch, [_race()])
    run.save_review(jid, form)
    slot = run.slot(jid)
    assert len(calls) == 1 and '"Please identify your race" empty [required] (new)' in calls[0]
    assert {'[data-aja-id="c9"]': "Asian"} in fake.more
    assert slot.prefilled.get('[data-aja-id="c9"]') == "Asian"
    assert states(run)[jid] == "ready" and fake.nexts == 0  # Claude's answer is a guess: C checks it first
    assert any("Claude filled" in p and "Please identify your race" in p for p in slot.problems)
    assert not runner.Run._can_continue(slot)


def test_claude_leaves_revealed_question_empty(tmp_db, monkeypatch):
    fake = RevealsOnSave()
    jid, run, form = _ready(tmp_db, monkeypatch, fake)
    _claude(monkeypatch, [PageRead(items=[], disagree=[])])
    run.save_review(jid, form)
    slot = run.slot(jid)
    assert states(run)[jid] == "ready" and fake.nexts == 0
    assert any("appeared after your answers" in p and "Please identify your race" in p for p in slot.problems)


def test_saved_answers_cover_revealed_question_without_claude(tmp_db, monkeypatch):
    _saved("Please identify your race", "Asian")
    fake = RevealsOnSave()
    jid, run, form = _ready(tmp_db, monkeypatch, fake)  # Claude raises if called
    run.save_review(jid, form)
    wait_for(lambda: fake.nexts == 1)


def test_questions_that_keep_appearing_after_save_stop_on_review(tmp_db, monkeypatch):
    fake = GrowsAfterSave(waves=[_c(3), _c(4), _c(5)])
    jid, run, form = _ready(tmp_db, monkeypatch, fake)
    calls = _claude(monkeypatch, [_race(), _fill(3), _fill(4), _fill(5)])
    run.save_review(jid, form)
    slot = run.slot(jid)
    assert len(calls) == 3  # three rounds, then C looks at the rest
    assert states(run)[jid] == "ready" and fake.nexts == 0 and slot.read_cut
    assert any("kept appearing" in p for p in slot.problems)
