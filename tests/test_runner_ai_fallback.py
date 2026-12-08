"""The run asks Claude for plain questions and fitted choices during lookup, and keeps the 3-confirm rule."""
import pytest

from app import ai, answers, filler, runner
from app.filler import Field
from tests.test_runner import FakeSession, no_ai, seed, states, wait_for

REMIND = Field("#r", "Reminder that you can only apply for one role", "select", required=True,
               options=["Yes, I understand", "No"])
GPA = Field("#g", "Overall GPA", "select", required=True, options=["Below 3.0", "3.0 - 3.74", "3.75 - 4.00"])
SCHOOL = Field("#s", "School", "select", required=True, options=["Boston University", "Stony Brook University"])
PLAIN = "Do you understand you can only apply for one role?"


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    runner.close()
    filler.set_choice_picker(None)


def start(db, fields, interpret=None, picker=None, profile=None):
    ids = seed(db, 1)
    fake = FakeSession(fields=fields)
    runner.close()
    run = runner.start_run(1, lambda ex: None if ids[0] in ex else db.get_job(ids[0]), no_ai,
                           profile=lambda: profile or {}, resume_path=lambda: None, session=lambda: fake,
                           interpret=interpret, picker=picker)
    wait_for(lambda: states(run).get(ids[0]) in ("ready", "done"))
    return run, ids[0], run.slot(ids[0]).plan


def test_plan_uses_plain_question_for_lookup(tmp_db):
    answers.record(PLAIN, "select", "Yes, I understand", "new", job_id=None)
    run, jid, plan = start(tmp_db, [REMIND], interpret=lambda l, t, o, c: (PLAIN, "short"))
    q = plan.questions[0]
    assert q.ask == PLAIN and q.text == PLAIN and q.lookup.answer == "Yes, I understand"


def test_plan_fits_saved_answer_with_picker(tmp_db):
    answers.record("Overall GPA", "select", "3.85", "new", job_id=None)
    seen = []
    def pick(question, answer, options):
        seen.append((question, answer))
        return "3.75 - 4.00"
    run, jid, plan = start(tmp_db, [GPA], picker=pick)
    q = plan.questions[0]
    assert (q.lookup.answer, q.fitted_from) == ("3.75 - 4.00", "3.85")
    assert seen == [("Overall GPA", "3.85")]


def test_plan_profile_value_through_picker(tmp_db):
    run, jid, plan = start(tmp_db, [SCHOOL], picker=lambda q, a, o: "Stony Brook University" if a == "SBU" else None,
                           profile={"school": "SBU"})
    q = plan.questions[0]
    assert (q.lookup.answer, q.lookup.auto, q.from_profile) == ("Stony Brook University", True, True)


def test_profile_choice_fills_without_a_stop_and_is_not_saved_as_an_answer(tmp_db):
    run, jid, plan = start(tmp_db, [SCHOOL], picker=lambda q, a, o: "Stony Brook University" if a == "SBU" else None,
                           profile={"school": "SBU"})
    wait_for(lambda: run.slot(jid).auto_pages == [1])
    assert answers.list_short() == []  # it comes from the Profile, which stays the one place it is kept


def test_save_fitted_answer_counts_as_confirm(tmp_db):
    from tests.test_runner import guess
    qid = guess("Overall GPA", "select", "3.85")
    run, jid, plan = start(tmp_db, [GPA], picker=lambda q, a, o: "3.75 - 4.00")
    run.save_review(jid, {f"a_{jid}_0": "3.75 - 4.00"})
    row = answers.get(qid)
    assert row["answer"] == "3.85" and row["confirm_streak"] == 1


def test_save_unrelated_choice_is_a_change(tmp_db):
    from tests.test_runner import guess
    qid = guess("Overall GPA", "select", "3.85")
    run, jid, plan = start(tmp_db, [GPA], picker=lambda q, a, o: "3.75 - 4.00")
    run.save_review(jid, {f"a_{jid}_0": "3.0 - 3.74"})
    row = answers.get(qid)
    assert row["answer"] == "3.0 - 3.74" and row["confirm_streak"] == 0


def test_answer_saved_under_plain_question(tmp_db):
    run, jid, plan = start(tmp_db, [REMIND], interpret=lambda l, t, o, c: (PLAIN, "short"))
    run.save_review(jid, {f"a_{jid}_0": "Yes, I understand"})
    assert answers.lookup(PLAIN, "select", matcher=lambda *a: None, classifier=answers.rule_kind).answer == "Yes, I understand"


def test_claude_stop_skips_interpret_and_picker(tmp_db):
    answers.record("Overall GPA", "select", "3.85", "new", job_id=None)
    picks = []
    def interpret(*a):
        raise ai.AIStop("Out of credit.")
    run = runner.Run(1, lambda ex: None, no_ai, lambda: {}, lambda: None, session=lambda: None,
                     interpret=interpret, picker=lambda *a: picks.append(a) or "3.75 - 4.00")
    assert run._ask(REMIND) == "" and "Out of credit." in run.notice
    q = filler.PlanQuestion(GPA, no_ai("Overall GPA", "select"))
    run._fit(q)
    assert picks == [] and q.lookup.answer is None
    from app import rules
    assert filler._picker["fn"] is rules.saved_pick  # matches Claude already made still count


def test_run_installs_fill_time_picker(tmp_db):
    calls = []
    pick = lambda q, a, o, strict=False: calls.append(a) or "3.75 - 4.00"
    start(tmp_db, [GPA], picker=pick)
    fn = filler._picker["fn"]
    assert fn("GPA", "3.85", ["3.75 - 4.00", "Below 3.75"]) == "3.75 - 4.00" == fn("GPA", "3.85", ["3.75 - 4.00", "Below 3.75"])
    assert calls == ["3.85"]  # Claude's match is saved as a rule, then reused


def test_review_shows_plain_question_and_site_label():
    from app.main import templates
    q = filler.PlanQuestion(REMIND, answers.Lookup(None, "writing", None, False), ask=PLAIN)
    plan = filler.FillPlan(questions=[q])
    html = templates.env.get_template("_questions.html").render(jid=1, plan=plan, prefilled={}, cover=False)
    assert f"<b>{PLAIN}</b>" in html and "Reminder that you can only apply for one role" in html
    assert 'draftIt("1", "1_0", "Do you understand' in html


def test_app_runs_use_claude_fallbacks():
    import inspect
    from app import main
    src = inspect.getsource(main)
    assert src.count("interpret=ai.interpret_field") == src.count("runner.start_run(") == 3
    assert src.count("picker=ai.pick_choice") == 3


HELPER = Field("input[name=question_9]", "question_9", "text", required=True, labelled=False, context="Select...")
SPON = Field("#v", "Visa?", "text", required=True)
SCHOOL_SEARCH = Field("#sc", "School", "combobox", required=True)


def _meaning(q, is_q=True, t="text"):
    from app.ai_models import FieldMeaning
    return FieldMeaning(question=q, kind="short", is_question=is_q, answer_type=t)


def test_not_a_question_is_left_off_review(tmp_db):
    readings = {"Select...": _meaning("Which option do you select?", False, "choice"),
                "Visa?": _meaning("Will you need visa sponsorship?", True, "yes_no")}
    run, jid, plan = start(tmp_db, [HELPER, SPON], interpret=lambda l, t, o, c: readings[l or c])
    helper = next(q for q in plan.questions if q.field is HELPER)
    assert helper.not_question and helper.no_memory
    from app.main import templates
    html = templates.env.get_template("_questions.html").render(jid=jid, plan=plan, prefilled={}, cover=False)
    assert "Which option do you select?" not in html
    assert "Skipped, not questions" in html and "Select..." in html
    run.save_review(jid, {f"a_{jid}_{plan.questions.index(helper)}": "x",
                          f"a_{jid}_{1 - plan.questions.index(helper)}": "Yes"})
    assert answers.lookup("Which option do you select?", "text", matcher=lambda *a: None,
                          classifier=answers.rule_kind).question_id is None


def test_yes_no_question_gets_yes_no_buttons(tmp_db):
    run, jid, plan = start(tmp_db, [SPON], interpret=lambda *a: _meaning("Will you need visa sponsorship?", True, "yes_no"))
    from app.main import templates
    html = templates.env.get_template("_questions.html").render(jid=jid, plan=plan, prefilled={}, cover=False)
    assert f'type="radio" name="a_{jid}_0" value="Yes"' in html and f'type="radio" name="a_{jid}_0" value="No"' in html


def test_search_question_says_it_searches(tmp_db):
    run, jid, plan = start(tmp_db, [SCHOOL_SEARCH], interpret=lambda *a: _meaning("Which school do you attend?", True, "search"))
    from app.main import templates
    html = templates.env.get_template("_questions.html").render(jid=jid, plan=plan, prefilled={}, cover=False)
    assert "typed into the site's search" in html


def test_skipped_required_field_does_not_block_auto_continue(tmp_db):
    q = filler.PlanQuestion(HELPER, answers.Lookup(None, "short", None, False), no_memory=True, not_question=True)
    plan = filler.FillPlan(questions=[q])
    slot = runner.Slot(1, "t", "c", plan=plan)
    run = runner.Run(1, lambda ex: None, no_ai, lambda: {}, lambda: None, session=lambda: None)
    assert run._can_continue(slot) is True
