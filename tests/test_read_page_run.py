"""The run: after the rules, Claude reads each form page and fills what they don't cover."""
import pytest

from app import ai, answers, rules, runner
from app.ai_models import Disagree, PageRead, ReadItem
from app.filler import Field
from app.pagemap import CTRL, MapControl, PageMap
from tests.test_runner import COLOR, FakeSession, no_ai, seed, states, wait_for

SPONSOR = MapControl(id="c2", kind="radio_group", label="Will you need sponsorship?", options=["Yes", "No"], required=True)
COLOR_C = MapControl(id="c1", kind="text", label="Favorite color", required=True)
HOST = "acme.test"


class Mapped(FakeSession):
    """A session with a page map: c1 is the scanned COLOR field, c2 a radio group the scan missed."""
    def __init__(self, controls=(COLOR_C, SPONSOR), grow=(), sig="s1", **kw):
        super().__init__(**kw)
        self.controls, self.grow, self.sig = list(controls), list(grow), sig
        self.start = len(self.controls)
        self.maps, self.more, self.located = 0, [], []

    def _pm(self):
        cs = {c.id: c for c in self.controls}
        sig = self.sig if len(cs) <= self.start else f"{self.sig}+{len(cs)}"  # new questions: a new sig, as on a real page
        return PageMap(lines=[CTRL + c.id for c in self.controls], controls=cs, sig=sig, cut=False)

    def page_map(self, job_id, fields):
        self.maps += 1
        links = {f.selector: "c1" for f in fields if f.selector == COLOR.selector}
        return self._pm(), links

    def prefill_job(self, job_id, plan, values, resume_path):
        super().prefill_job(job_id, plan, values, resume_path)
        if self.grow:
            self.controls.append(self.grow.pop(0))

    def fill_more(self, job_id, plan, values):
        self.more.append(dict(values))
        if self.grow:
            self.controls.append(self.grow.pop(0))
        return []

    def snapshot_page(self, job_id):
        return {"host": HOST}

    def locate_question(self, job_id, question):
        self.located.append(question)
        return HOST

    def next_page(self, job_id):
        return ("final", [])


def _claude(monkeypatch, reads=None, exc=None):
    calls = []

    def fake(outline, profile, saved, resume, job, client=None):
        calls.append(outline)
        if exc:
            raise exc
        return reads.pop(0) if reads else PageRead(items=[], disagree=[])
    monkeypatch.setattr(runner, "read_page", fake)
    return calls


def _run(tmp_db, fake, interpret=lambda *a: ("", ""), profile=None):
    ids = seed(tmp_db, 1)

    def next_job(exclude):
        return None if ids[0] in exclude else tmp_db.get_job(ids[0])
    runner.close()
    prof = {**{f"k{i}": f"v{i}" for i in range(3, 7)}, **(profile or {})}  # what _fill(i) names by key
    run = runner.start_run(1, next_job, no_ai, profile=lambda: prof, resume_path=lambda: None,
                           session=lambda: fake, interpret=interpret)
    wait_for(lambda: states(run).get(ids[0]) in ("ready", "done", "error"))
    return ids[0], run


def sponsor(value="No", source="saved"):
    return ReadItem(question="Will you need sponsorship?", controls=["c2"], do="press", value=value, source=source,
                    note="assumed" if source == "guess" else "")


@pytest.fixture(autouse=True)
def _cleanup(tmp_db):
    answers.record("Do you need visa sponsorship?", "radio", "No", "new", None)  # what sponsor() claims as saved
    yield
    runner.close()


def test_unscanned_question_is_filled_from_read(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, [PageRead(items=[sponsor()], disagree=[])])
    fake = Mapped(fields=[COLOR])
    jid, run = _run(tmp_db, fake)
    assert '[c2] radio_group "Will you need sponsorship?"' in calls[0]
    assert fake.prefilled[0][1]['[data-aja-id="c2"]'] == "No"
    assert fake.located == ["Will you need sponsorship?"]


def test_guess_blocks_auto_continue(tmp_db, monkeypatch):
    qid = answers.record("Favorite color", "text", "blue", "new", None)
    for _ in range(3):
        answers.record("Favorite color", "text", "blue", "confirmed", None, qid)
    _claude(monkeypatch, [PageRead(items=[sponsor("Yes", "guess")], disagree=[])])
    fake = Mapped(fields=[COLOR])
    jid, run = _run(tmp_db, fake)
    slot = run.slot(jid)
    assert states(run)[jid] == "ready" and slot.auto_pages == []
    q = next(q for q in slot.plan.questions if q.from_read)
    assert q.guess_note == "assumed" and fake.prefilled[0][1]['[data-aja-id="c2"]'] == "Yes"


def test_clean_read_lets_page_auto_continue(tmp_db, monkeypatch):
    qid = answers.record("Favorite color", "text", "blue", "new", None)
    for _ in range(3):
        answers.record("Favorite color", "text", "blue", "confirmed", None, qid)
    _claude(monkeypatch, [PageRead(items=[sponsor()], disagree=[])])
    jid, run = _run(tmp_db, Mapped(fields=[COLOR]))
    wait_for(lambda: states(run)[jid] == "done")


def test_claude_off_plan_unchanged(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, exc=AssertionError("Claude called"))
    fake = Mapped(fields=[COLOR])
    jid, run = _run(tmp_db, fake, interpret=None)
    assert calls == [] and [q.field.selector for q in run.slot(jid).plan.questions] == ["#c"]


def test_usage_limit_sets_notice(tmp_db, monkeypatch):
    _claude(monkeypatch, exc=ai.AIStop("You've hit your Claude plan's usage limit."))
    jid, run = _run(tmp_db, Mapped(fields=[COLOR]))
    assert states(run)[jid] == "ready" and "usage limit" in run.snapshot()["notice"]
    assert len(run.slot(jid).plan.questions) == 1


def test_error_means_no_read(tmp_db, monkeypatch):
    _claude(monkeypatch, exc=RuntimeError("boom"))
    jid, run = _run(tmp_db, Mapped(fields=[COLOR]))
    assert states(run)[jid] == "ready" and run.slot(jid).missed == [] and len(run.slot(jid).plan.questions) == 1


def test_known_page_not_read_again(tmp_db, monkeypatch):
    rules.mark_read(HOST, "s1")
    qid = answers.record("Favorite color", "text", "blue", "new", None)
    calls = _claude(monkeypatch, exc=AssertionError("Claude called"))
    jid, run = _run(tmp_db, Mapped(controls=[COLOR_C], fields=[COLOR]))
    assert calls == [] and states(run)[jid] in ("ready", "done")


def test_new_question_changes_sig_and_reads(tmp_db, monkeypatch):
    rules.mark_read(HOST, "s1")
    calls = _claude(monkeypatch, [PageRead(items=[sponsor()], disagree=[])])
    _run(tmp_db, Mapped(fields=[COLOR], sig="s2"))
    assert len(calls) == 1


def test_clean_read_marks_page_read(tmp_db, monkeypatch):
    answers.record("Favorite color", "text", "blue", "new", None)
    _claude(monkeypatch, [PageRead(items=[sponsor()], disagree=[])])
    _run(tmp_db, Mapped(fields=[COLOR]))
    assert rules.read_page_known(HOST, "s1")


def test_site_exception_applied_without_claude(tmp_db, monkeypatch):
    rules.save_exception(HOST, "Favorite color", "question_match", "green", "value", "site asks about logo color")
    calls = _claude(monkeypatch, exc=AssertionError("Claude called"))
    jid, run = _run(tmp_db, Mapped(fields=[COLOR]), interpret=None)
    q = run.slot(jid).plan.questions[0]
    assert q.lookup.answer == "green" and q.lookup.auto and [r.kind for r in q.refs] == ["exception"]


def test_refused_item_on_red_card(tmp_db, monkeypatch):
    bad = ReadItem(question="Ghost question", controls=["c99"], do="type", value="x", source="guess")
    _claude(monkeypatch, [PageRead(items=[bad], disagree=[])])
    jid, run = _run(tmp_db, Mapped(fields=[COLOR]))
    assert [m.question for m in run.slot(jid).missed] == ["Ghost question"]


def test_session_without_page_map_uses_old_check(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, exc=AssertionError("Claude called"))
    monkeypatch.setattr(runner, "missed_questions", lambda text, found: __import__("app.ai_models", fromlist=["x"]).MissedQuestions(questions=[]))

    class Texty(FakeSession):
        def page_text(self, job_id):
            return "text"
    jid, run = _run(tmp_db, Texty(fields=[COLOR]))
    assert calls == [] and states(run)[jid] == "ready"


def test_exception_forgotten_when_you_change_it(tmp_db, monkeypatch):
    opts = ["Yes", "No"]
    colour = Field("#c", "Favorite color", "select", required=True, options=["blue", "green"])
    rules.save_exception(HOST, "Favorite color", "choice_match", "green", "value", "x")
    _claude(monkeypatch, [PageRead(items=[], disagree=[Disagree(control="c1", about="match", better="blue",
                                                               better_kind="value", scope="this_question_on_site",
                                                               reason="r")])])
    jid, run = _run(tmp_db, Mapped(controls=[MapControl(id="c1", kind="select", label="Favorite color",
                                                        options=["blue", "green"])], fields=[colour]))
    q = run.slot(jid).plan.questions[0]
    assert q.changed_rule == "r" and q.lookup.answer == "blue"
    run.save_review(jid, {f"a_{jid}_0": "green"})
    assert rules.exception_for(HOST, "Favorite color") is None


def test_exception_forgotten_when_field_fails(tmp_db, monkeypatch):
    rules.save_exception(HOST, "Favorite color", "question_match", "green", "value", "x")
    _claude(monkeypatch)

    class Failing(Mapped):
        def prefill_job(self, job_id, plan, values, resume_path):
            super().prefill_job(job_id, plan, values, resume_path)
            return ["Couldn't pick “green” for “Favorite color”. Choose it in the tab yourself."], None
    _run(tmp_db, Failing(fields=[COLOR]))
    assert rules.exception_for(HOST, "Favorite color") is None


def test_check_again_forces_read(tmp_db, monkeypatch):
    answers.record("Favorite color", "text", "blue", "new", None)
    calls = _claude(monkeypatch, [PageRead(items=[sponsor()], disagree=[]), PageRead(items=[], disagree=[])])
    jid, run = _run(tmp_db, Mapped(fields=[COLOR]))
    run.check_missed(jid)
    assert len(calls) == 2


# ---- Task 6: follow-up questions that appear after filling ----
def _c(i):
    return MapControl(id=f"c{i}", kind="text", label=f"Follow-up {i}", required=False)


def _fill(i):
    return PageRead(items=[ReadItem(question=f"Follow-up {i}", controls=[f"c{i}"], do="type", value=f"v{i}",
                                    source="guess")], disagree=[])


def test_followup_question_filled(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, [PageRead(items=[sponsor()], disagree=[]), _fill(3)])
    fake = Mapped(fields=[COLOR], grow=[_c(3)])
    jid, run = _run(tmp_db, fake)
    wait_for(lambda: fake.more)
    assert fake.more[0] == {'[data-aja-id="c3"]': "v3"}
    assert len(calls) == 2 and '"Follow-up 3" empty (new)' in calls[1]


def test_followups_stop_after_three_rounds(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, [PageRead(items=[sponsor()], disagree=[]), _fill(3), _fill(4), _fill(5)])
    fake = Mapped(fields=[COLOR], grow=[_c(3), _c(4), _c(5), _c(6)])
    jid, run = _run(tmp_db, fake)
    wait_for(lambda: states(run)[jid] == "ready" and run.slot(jid).read_cut)
    assert len(calls) == 4 and len(fake.more) == 3
    assert not runner.Run._can_continue(run.slot(jid))


def test_no_followup_when_map_unchanged(tmp_db, monkeypatch):
    calls = _claude(monkeypatch, [PageRead(items=[sponsor()], disagree=[])])
    fake = Mapped(fields=[COLOR])
    jid, run = _run(tmp_db, fake)
    assert len(calls) == 1 and fake.more == []


def test_followup_values_count_as_prefilled(tmp_db, monkeypatch):
    _claude(monkeypatch, [PageRead(items=[sponsor()], disagree=[]), _fill(3)])
    fake = Mapped(fields=[COLOR], grow=[_c(3)])
    jid, run = _run(tmp_db, fake)
    wait_for(lambda: states(run)[jid] == "ready")
    assert run.slot(jid).prefilled.get('[data-aja-id="c3"]') == "v3"
    assert run.slot(jid).prefilled.get('[data-aja-id="c2"]') == "No"



def test_followups_run_off_the_browser_worker_and_skip_profile(tmp_db, monkeypatch):
    import threading
    _claude(monkeypatch, [PageRead(items=[sponsor()], disagree=[]), _fill(3)])
    first = Field("#f", "First name", "text", required=True)

    class Watch(Mapped):
        def prefill_job(self, job_id, plan, values, resume_path):
            self.worker = threading.current_thread()
            super().prefill_job(job_id, plan, values, resume_path)

        def fill_more(self, job_id, plan, values):
            self.more_thread, self.more_known = threading.current_thread(), dict(plan.known)
            return super().fill_more(job_id, plan, values)
    fake = Watch(fields=[COLOR, first], grow=[_c(3)])
    jid, run = _run(tmp_db, fake, profile={"first_name": "Ann"})
    wait_for(lambda: fake.more and states(run)[jid] == "ready")
    assert fake.more_thread is not fake.worker and fake.more_known == {}


# ---- deferred review items ----
def test_merge_error_means_no_read(tmp_db, monkeypatch):
    from app import readpage
    _claude(monkeypatch, [PageRead(items=[sponsor()], disagree=[])])
    monkeypatch.setattr(readpage, "merge", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    jid, run = _run(tmp_db, Mapped(fields=[COLOR]))
    assert states(run)[jid] == "ready" and len(run.slot(jid).plan.questions) == 1


def test_claude_sees_few_saved_answers_and_none_address_like(tmp_db, monkeypatch):
    got = {}

    def fake(outline, profile, saved, resume, job, client=None):
        got.update(profile=profile, saved=saved)
        return PageRead(items=[], disagree=[])
    monkeypatch.setattr(runner, "read_page", fake)
    answers.record("Street address", "text", "12 Main St", "new", None)
    answers.record("Zip code", "text", "11790", "new", None)
    for i in range(60):
        answers.record(f"Question number {i} about you", "text", f"a{i}", "new", None)
    _run(tmp_db, Mapped(fields=[COLOR]), profile={"school": "SBU", "locations": "NYC", "keywords": "python"})
    texts = [q for q, _ in got["saved"]]
    assert "Street address" not in texts and "Zip code" not in texts and len(texts) <= runner.SAVED_FOR_CLAUDE
    assert got["profile"].get("school") == "SBU" and "locations" not in got["profile"] and "keywords" not in got["profile"]


# ---- known pages are fast: no Claude when the rules cover them ----
OPTIONAL = MapControl(id="c9", kind="text", label="Middle name", required=False)
MIDDLE = Field("#m", "Middle name", "text")


def test_read_with_a_guess_still_marks_page(tmp_db, monkeypatch):
    answers.record("Favorite color", "text", "blue", "new", None)
    _claude(monkeypatch, [PageRead(items=[sponsor("Yes", "guess")], disagree=[])])
    _run(tmp_db, Mapped(fields=[COLOR]))
    assert rules.read_page_known(HOST, "s1")


def test_known_page_skips_read_with_optional_question_left_empty(tmp_db, monkeypatch):
    rules.mark_read(HOST, "s1")
    answers.record("Favorite color", "text", "blue", "new", None)
    calls = _claude(monkeypatch, exc=AssertionError("Claude called"))
    jid, run = _run(tmp_db, Mapped(controls=[COLOR_C, OPTIONAL], fields=[COLOR, MIDDLE]))
    assert calls == [] and states(run)[jid] in ("ready", "done")


def test_known_page_reads_when_a_required_question_is_empty(tmp_db, monkeypatch):
    rules.mark_read(HOST, "s1")
    calls = _claude(monkeypatch, [PageRead(items=[], disagree=[])])
    _run(tmp_db, Mapped(controls=[COLOR_C], fields=[COLOR]))  # Favorite color is required, nothing saved
    assert len(calls) == 1


def _saved(text, value):
    qid = answers.record(text, "text", value, "new", None)
    answers.record(text, "text", value, "confirmed", None, qid)


def test_followup_with_saved_answer_filled_without_claude(tmp_db, monkeypatch):
    _saved("Favorite color", "blue")
    _saved("Follow-up 3", "saved three")
    rules.mark_read(HOST, "s1")
    calls = _claude(monkeypatch, exc=AssertionError("Claude called"))
    fake = Mapped(controls=[COLOR_C], fields=[COLOR], grow=[_c(3)])
    jid, run = _run(tmp_db, fake)
    wait_for(lambda: fake.more)
    assert calls == [] and fake.more[0] == {'[data-aja-id="c3"]': "saved three"}
    wait_for(lambda: states(run)[jid] in ("ready", "done"))
    assert run.slot(jid).prefilled.get('[data-aja-id="c3"]') == "saved three"


def test_followup_read_is_remembered(tmp_db, monkeypatch):
    _saved("Favorite color", "blue")
    calls = _claude(monkeypatch, [PageRead(items=[], disagree=[]), _fill(3)])
    _run(tmp_db, Mapped(controls=[COLOR_C], fields=[COLOR], grow=[_c(3)]))
    wait_for(lambda: len(calls) == 2)
    wait_for(lambda: rules.read_page_known(HOST, "s1+2"))
    runner.close()
    calls2 = _claude(monkeypatch, exc=AssertionError("Claude called"))  # same page again: optional follow-up empty
    fake = Mapped(controls=[COLOR_C], fields=[COLOR], grow=[_c(3)])
    jid, run = _run(tmp_db, fake)
    wait_for(lambda: states(run)[jid] in ("ready", "done"))
    assert calls2 == []
