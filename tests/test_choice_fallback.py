"""AI fallback when a choice doesn't text-match, Enter on Workday search boxes, context for unlabelled fields."""
import time
from pathlib import Path

import pytest

from app import answers, filler
from tests.test_dropdowns import session  # noqa: F401  (browser session fixture)

FORMS = Path(__file__).parent / "fixtures" / "forms"
F, L, Q = filler.Field, answers.Lookup, filler.PlanQuestion


@pytest.fixture(autouse=True)
def no_hook():
    filler.set_choice_picker(None)
    yield
    filler.set_choice_picker(None)


def _open(session, name, jid=7):
    job = {"id": jid, "url": (FORMS / name).as_uri(), "apply_url": None, "apply_mode": "auto"}
    return {f.label: f for f in session.open_job(job)}, (lambda: session._pages[jid])


def test_search_box_presses_enter_even_with_stale_list(session):
    _, pg = _open(session, "prompt_stale.html")
    session.call(lambda ctx: filler._choose(pg(), F("#sc", "School", "combobox"), "Stony Brook University"))
    assert session.call(lambda ctx: pg().inner_text("#chips")) == "Stony Brook University"


def test_search_box_gives_up_when_results_never_change(session):
    _, pg = _open(session, "prompt_stale.html")
    session.call(lambda ctx: pg().evaluate("() => document.body.dataset.enter = 'off'"))
    t = time.time()
    with pytest.raises(filler.ChoiceNotFound):
        session.call(lambda ctx: filler._choose(pg(), F("#sc", "School", "combobox"), "Stony Brook University"))
    assert time.time() - t < 15


def test_choose_uses_ai_pick_on_miss(session):
    seen = []
    def pick(question, answer, options):
        seen.append((question, answer, list(options)))
        return "Bachelor's Degree"
    filler.set_choice_picker(pick)
    f, pg = _open(session, "dropdowns.html")
    session.call(lambda ctx: filler._choose(pg(), f["Degree"], "B.S. in Computer Science"))
    assert session.call(lambda ctx: pg().evaluate("() => document.getElementById('deg').innerText")) == "Bachelor's Degree"
    assert seen[0][0] == "Degree" and "PhD" in seen[0][2]


def test_choose_ai_none_raises_choice_not_found(session):
    filler.set_choice_picker(lambda q, a, o: None)
    f, pg = _open(session, "dropdowns.html")
    with pytest.raises(filler.ChoiceNotFound):
        session.call(lambda ctx: filler._choose(pg(), f["Degree"], "Associate of Arts"))


def test_choose_no_hook_raises_choice_not_found(session):
    f, pg = _open(session, "dropdowns.html")
    with pytest.raises(filler.ChoiceNotFound):
        session.call(lambda ctx: filler._choose(pg(), f["Degree"], "B.S. in Computer Science"))


def test_scan_unlabelled_field_reads_context(session):
    f, _ = _open(session, "unlabelled.html")
    box = next(x for x in f.values() if x.field_type == "textarea")
    assert not box.labelled and box.context == "Please feel free to write in your GPA below"
    assert f["What is your overall GPA?"].context == ""


def test_ai_pick_is_cached_and_never_raises():
    calls = []
    def pick(q, a, o):
        calls.append(a)
        raise RuntimeError("down") if a == "bad" else None
    filler.set_choice_picker(lambda q, a, o: calls.append(a) or "X")
    assert filler.ai_pick("Q", "a", ["X", "Y"]) == "X"
    assert filler.ai_pick("Q", "a", ["X", "Y"]) == "X"
    assert calls == ["a"]
    filler.set_choice_picker(pick)
    assert filler.ai_pick("Q", "bad", ["X"]) is None


def test_fit_lookup_uses_picker():
    q = Q(F("#g", "GPA", "select", options=["Below 3.0", "3.75 - 4.00"]), L(1, "short", "3.85", True))
    filler.fit_lookup(q, picker=lambda question, answer, options: "3.75 - 4.00")
    assert (q.lookup.answer, q.lookup.auto, q.fitted_from) == ("3.75 - 4.00", True, "3.85")


def test_fit_lookup_records_fitted_from_on_text_fit():
    q = Q(F("#a", "Authorized?", "radio", options=["Yes, I am authorized", "No"]), L(2, "short", "Yes", False))
    filler.fit_lookup(q)
    assert (q.lookup.answer, q.fitted_from) == ("Yes, I am authorized", "Yes")
    filler.fit_lookup(q)  # fitting again keeps the original saved answer
    assert q.fitted_from == "Yes"


def test_fit_lookup_picker_none_drops_answer():
    q = Q(F("#g", "GPA", "select", options=["Below 3.0"]), L(1, "short", "3.85", True))
    filler.fit_lookup(q, picker=lambda *a: None)
    assert (q.lookup.answer, q.lookup.auto) == (None, False)


def test_plan_question_text_prefers_plain_question():
    q = Q(F("#r", "Reminder that you can only apply for one role", "select"), None)
    assert q.text == q.field.label
    q.ask = "Do you understand you can only apply for one role?"
    assert q.text == q.ask


def test_plan_fill_unlabelled_with_context_is_asked():
    fields = [F("textarea[name=q]", "question_99", "textarea", labelled=False, context="Write in your GPA below"),
              F("input[name=x]", "x", "text", labelled=False)]
    plan = filler.plan_fill(fields, {}, lambda l, t: L(None, "short", None, False))
    assert [q.no_memory for q in plan.questions] == [False, True]


def test_fit_lookup_checkbox_group_uses_picker_per_item():
    q = Q(F("#u", "Updates", "checkbox_group", options=["Events", "Internship / Job Openings"]),
          L(1, "short", "Events; Jobs", True))
    filler.fit_lookup(q, picker=lambda question, answer, options: "Internship / Job Openings" if answer == "Jobs" else None)
    assert (q.lookup.answer, q.fitted_from) == ("Events; Internship / Job Openings", "Events; Jobs")


def test_scan_skips_react_select_required_input(session):
    f, _ = _open(session, "react_select_required.html")
    assert sorted((x.label, x.field_type) for x in f.values()) == [
        ("GitHub Profile", "text"), ("Preferred coding language", "combobox"),
        ("Will you require visa sponsorship?", "combobox")]


def test_rescan_waits_for_a_page_drawn_in_pieces(session):
    _, pg = _open(session, "generic.html")
    session.call(lambda ctx: pg().goto((FORMS / "progressive.html").as_uri()))
    labels = {f.label for f in session.rescan(7)}
    assert {"Given Name(s)", "Previously employed here?", "Phone Number"} <= labels
