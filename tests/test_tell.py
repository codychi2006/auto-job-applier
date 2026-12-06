"""Tell Claude what to do on a page: Claude's steps are checked, run in the tab, and saved as a site rule."""
import pytest

from app import ai, filler, runner
from app.ai_models import PageStep, PageSteps

SNAP = {"host": "jobs.x.com", "path": "/apply", "title": "Apply", "headings": ["My Experience"],
        "buttons": ["Add work experience", "Autofill with Resume", "Next", "Submit application"],
        "inputs": [["Email", "email"], ["Password", "password"], ["Remember me", "checkbox"], ["Resume", "file"],
                   ["Company", "text"]],
        "text": "My Experience"}
PROFILE = {"email": "me@x.com", "first_name": "Cody"}
QUESTIONS = {"Are you authorized to work?": ["Yes", "No"], "Company": []}


# ---- Task 1: AI call and storage ----
def test_follow_instruction_sends_instruction_and_page(tmp_db):
    from tests.fakeai import FakeClient
    out = PageSteps(steps=[PageStep(do="click", target="Add work experience")], note="Adds a work entry")
    fake = FakeClient(default=out)
    got = ai.follow_instruction(SNAP, "add my work experience", list(QUESTIONS), ["email"], client=fake)
    assert got == out
    sent = fake.calls[0]["messages"][0]["content"]
    assert "add my work experience" in sent and "Add work experience" in sent and "Are you authorized" in sent
    assert "me@x.com" not in sent


def test_steps_pattern_round_trip(tmp_db):
    steps = [{"do": "click", "target": "Add work experience", "value": None, "profile_key": None}]
    tmp_db.save_page_pattern("a.com", "fp", "told", "steps", None, "add my work", steps=steps, source="told")
    p = tmp_db.page_pattern("a.com", "fp")
    assert p["steps"] == steps and p["source"] == "told" and p["action"] == "steps"
    assert tmp_db.page_patterns()[0]["steps"] == steps
    tmp_db.save_page_pattern("a.com", "fp2", "continue", "click", "Go", "x")
    assert tmp_db.page_pattern("a.com", "fp2")["steps"] == []


# ---- Task 2: checking steps ----
def chk(*steps, has_resume=True):
    return runner.check_steps([PageStep(**s) for s in steps], SNAP, QUESTIONS, PROFILE, has_resume)


@pytest.mark.parametrize("steps, why", [
    ([{"do": "click", "target": "Submit application"}], "Submit"),
    ([{"do": "click", "target": "Proceed"}], "Proceed"),
    ([{"do": "type", "target": "Password", "value": "x"}], "password"),
    ([{"do": "type", "target": "Company", "profile_key": "phone"}], "phone"),
    ([{"do": "choose", "target": "Are you authorized to work?", "value": "Maybe"}], "Maybe"),
    ([{"do": "tick", "target": "Email"}], "Email"),
    ([], "nothing"),
])
def test_unsafe_steps_are_refused(steps, why):
    got, err = chk(*steps)
    assert got == [] and why.lower() in err.lower()


def test_upload_needs_a_resume():
    got, err = chk({"do": "upload_resume", "target": "Resume"}, has_resume=False)
    assert got == [] and "resume" in err.lower()


def test_literal_profile_value_is_kept_as_profile_key():
    got, err = chk({"do": "type", "target": "Email", "value": "ME@x.com"},
                   {"do": "type", "target": "Company", "value": "Acme"},
                   {"do": "tick", "target": "Remember me"},
                   {"do": "choose", "target": "Are you authorized to work?", "value": "yes"},
                   {"do": "click", "target": "Add work experience"},
                   {"do": "upload_resume", "target": "Resume"})
    assert err is None
    assert got == [{"do": "type", "target": "Email", "value": None, "profile_key": "email"},
                   {"do": "type", "target": "Company", "value": "Acme", "profile_key": None},
                   {"do": "tick", "target": "Remember me", "value": None, "profile_key": None},
                   {"do": "choose", "target": "Are you authorized to work?", "value": "Yes", "profile_key": None},
                   {"do": "click", "target": "Add work experience", "value": None, "profile_key": None},
                   {"do": "upload_resume", "target": "Resume", "value": None, "profile_key": None}]
