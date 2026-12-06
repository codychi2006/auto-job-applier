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
    wait_for(lambda: states(run).get(ids[0]) == "ready")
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
    assert (q.lookup.answer, q.lookup.auto) == ("Stony Brook University", False)


def test_save_fitted_answer_counts_as_confirm(tmp_db):
    qid = answers.record("Overall GPA", "select", "3.85", "new", job_id=None)
    run, jid, plan = start(tmp_db, [GPA], picker=lambda q, a, o: "3.75 - 4.00")
    run.save_review(jid, {f"a_{jid}_0": "3.75 - 4.00"})
    row = answers.get(qid)
    assert row["answer"] == "3.85" and row["confirm_streak"] == 1


def test_save_unrelated_choice_is_a_change(tmp_db):
    qid = answers.record("Overall GPA", "select", "3.85", "new", job_id=None)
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
    assert picks == [] and q.lookup.answer is None and filler._picker["fn"] is None


def test_run_installs_fill_time_picker(tmp_db):
    pick = lambda q, a, o, strict=False: None
    start(tmp_db, [GPA], picker=pick)
    assert filler._picker["fn"] is pick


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
