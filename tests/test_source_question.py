"""'How did you hear about us?': the saved answer is the intent. Each company lists its own choices, so the closest
one on this list is picked (Claude), else this list's "Other", and never a choice from another company's list."""
import pytest

from app import ai, answers, filler, rules, runner
from app.ai_models import ChoicePick
from app.filler import Field
from tests.fakeai import FakeClient
from tests.test_runner import FakeSession, no_ai, seed, states, wait_for

F, L, Q = filler.Field, answers.Lookup, filler.PlanQuestion
HEAR = "How did you hear about us?"
ACME = ["Career Fair", "Company Careers Site", "Employee Referral", "Other"]


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    runner.close()
    filler.set_choice_picker(None)


def hear(options, saved="LinkedIn", label=HEAR):
    return Q(F("#h", label, "select", options=options), L(1, "short", saved, True))


@pytest.mark.parametrize("text", [HEAR, "How Did You Hear About This Position?", "Where did you find this job?",
                                  "Source", "Referral source", "How did you learn about this opportunity?",
                                  "Where did you first hear about us?"])
def test_source_questions_are_recognised(text):
    assert filler.is_source_question(text)


@pytest.mark.parametrize("text", ["Will you require sponsorship?", "Degree", "Overall GPA", "Are you 18 or older?",
                                  "Were you referred by an employee? If so, who?", "Open source contributions"])
def test_other_questions_are_not(text):
    assert not filler.is_source_question(text)


def test_closest_choice_on_this_list_when_none_means_the_same():
    seen = []

    def closest(question, answer, options):
        seen.append((question, answer, list(options)))
        return "Company Careers Site"
    q = hear(ACME)
    filler.fit_lookup(q, lambda *a: None, closest=closest)
    assert (q.lookup.answer, q.lookup.auto, q.fitted_from) == ("Company Careers Site", True, "LinkedIn")
    assert seen == [(HEAR, "LinkedIn", ACME)]


def test_other_when_nothing_is_close():
    q = hear(ACME)
    filler.fit_lookup(q, lambda *a: None, closest=lambda *a: None)
    assert (q.lookup.answer, q.fitted_from) == ("Other", "LinkedIn")


def test_other_with_its_own_wording_and_inside_a_group():
    q = hear(["Indeed", "Glassdoor", "Other (please specify)"])
    filler.fit_lookup(q)
    assert q.lookup.answer == "Other (please specify)"
    q = hear(["Job Board > Indeed", "Other > Other"])
    filler.fit_lookup(q)
    assert q.lookup.answer == "Other > Other"


def test_a_closest_pick_not_on_the_list_is_never_kept():
    q = hear(ACME)
    filler.fit_lookup(q, closest=lambda *a: "LinkedIn Jobs")  # another company's choice
    assert q.lookup.answer == "Other"


def test_left_for_c_when_no_close_choice_and_no_other():
    q = hear(["Career Fair", "Employee Referral"])
    filler.fit_lookup(q, closest=lambda *a: None)
    assert (q.lookup.answer, q.lookup.auto) == (None, False)


def test_rules_stage_does_not_settle_on_other_before_claude_looks():
    q = hear(ACME)
    filler.fit_lookup(q, rules.saved_pick, closest=rules.saved_closest, other=False)
    assert q.lookup.answer is None


def test_a_real_match_still_wins_over_other():
    q = hear(["Job Board > LinkedIn", "Other"])
    filler.fit_lookup(q, closest=lambda *a: "Other")
    assert q.lookup.answer == "Job Board > LinkedIn"


def test_other_questions_keep_their_no_guess_rule():
    q = Q(F("#s", "Will you require sponsorship?", "select", options=["Yes", "Other"]), L(1, "short", "Maybe", True))
    filler.fit_lookup(q, closest=lambda *a: "Yes")
    assert q.lookup.answer is None


def test_closest_picks_are_remembered_apart_from_same_meaning_ones(tmp_db):
    calls = []

    def pick(question, answer, options, strict=False, closest=False):
        calls.append(closest)
        return "Company Careers Site" if closest else None
    p = rules.remembering(pick)
    assert p(HEAR, "LinkedIn", ACME) is None
    assert p(HEAR, "LinkedIn", ACME, closest=True) == "Company Careers Site"
    assert p(HEAR, "LinkedIn", list(reversed(ACME)), closest=True) == "Company Careers Site"
    assert calls == [False, True]
    assert rules.saved_closest(HEAR, "LinkedIn", ACME) == "Company Careers Site"
    assert rules.saved_pick(HEAR, "LinkedIn", ACME) is None


def test_pick_choice_closest_asks_for_the_nearest_choice(tmp_db):
    fake = FakeClient(default=ChoicePick(choice="Company Careers Site"))
    assert ai.pick_choice(HEAR, "LinkedIn", ACME, client=fake, closest=True) == "Company Careers Site"
    system = str(fake.calls[0].get("system", "")) + str(fake.calls[0]["messages"])
    assert "closest" in system.lower() and "other" in system.lower()


def test_pick_choice_closest_never_returns_an_unlisted_choice(tmp_db):
    fake = FakeClient(default=ChoicePick(choice="LinkedIn"))
    assert ai.pick_choice(HEAR, "LinkedIn", ACME, client=fake, closest=True) is None


def test_run_picks_the_closest_choice_and_keeps_the_saved_intent(tmp_db):
    answers.record(HEAR, "select", "LinkedIn", "new", job_id=None)
    field = Field("#h", HEAR, "select", required=True, options=ACME)
    ids = seed(tmp_db, 1)
    fake = FakeSession(fields=[field])
    asked = []

    def pick(question, answer, options, closest=False):
        asked.append(closest)
        return "Company Careers Site" if closest else None
    runner.close()
    run = runner.start_run(1, lambda ex: None if ids[0] in ex else tmp_db.get_job(ids[0]), no_ai,
                           profile=lambda: {}, resume_path=lambda: None, session=lambda: fake, picker=pick)
    wait_for(lambda: states(run).get(ids[0]) in ("ready", "done"))
    q = run.slot(ids[0]).plan.questions[0]
    assert (q.lookup.answer, q.fitted_from) == ("Company Careers Site", "LinkedIn")
    assert asked == [False, True]


def test_run_without_claude_falls_back_to_other(tmp_db):
    answers.record(HEAR, "select", "LinkedIn", "new", job_id=None)
    field = Field("#h", HEAR, "select", required=True, options=ACME)
    ids = seed(tmp_db, 1)
    fake = FakeSession(fields=[field])
    runner.close()
    run = runner.start_run(1, lambda ex: None if ids[0] in ex else tmp_db.get_job(ids[0]), no_ai,
                           profile=lambda: {}, resume_path=lambda: None, session=lambda: fake)
    wait_for(lambda: states(run).get(ids[0]) in ("ready", "done"))
    q = run.slot(ids[0]).plan.questions[0]
    assert (q.lookup.answer, q.fitted_from) == ("Other", "LinkedIn")
