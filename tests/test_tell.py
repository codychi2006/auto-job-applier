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


# ---- Task 3: running steps in the tab ----
import shutil  # noqa: E402
from pathlib import Path  # noqa: E402

FORMS = Path(__file__).parent / "fixtures" / "forms"
EXE = shutil.which("google-chrome") or shutil.which("chromium")


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr(filler, "account_email", lambda: "")

    def launch(p, profile_dir):
        kw = {"executable_path": EXE} if EXE else {}
        return p.chromium.launch_persistent_context(str(tmp_path / "prof"), headless=True, **kw)
    s = filler.BrowserSession(launcher=launch)
    yield s
    s.close()
    s._thread.join(timeout=15)


def _open(session):
    return session.open_job({"id": 1, "url": (FORMS / "tell.html").as_uri(), "apply_url": None, "apply_mode": "auto"})


def test_do_steps_clicks_types_chooses_and_uploads(session, tmp_path):
    _open(session)
    cv = tmp_path / "cv.pdf"
    cv.write_bytes(b"%PDF-1.4")
    outcome, fields = session.do_steps(1, [("click", "Add work experience", None), ("type", "Company", "Acme"),
                                           ("choose", "Are you authorized to work?", "Yes"),
                                           ("upload_resume", "Resume", None)], resume_path=cv)
    assert outcome == "next" and "Company" in [f.label for f in fields]
    got = session.call(lambda ctx: session._pages[1].evaluate(
        "() => [document.getElementById('c').value, document.getElementById('a').value, "
        "document.getElementById('r').files.length]"))
    assert got == ["Acme", "Yes", 1]


def test_do_steps_refuses_submit_and_missing_buttons(session):
    _open(session)
    with pytest.raises(ValueError):
        session.do_steps(1, [("click", "Submit", None)])
    with pytest.raises(ValueError):
        session.do_steps(1, [("click", "Not here", None)])
