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


# ---- Task 4: Run.tell and replay ----
from tests.test_runner import COLOR, FakeSession, seed, states, wait_for  # noqa: E402

COMPANY = filler.Field("#co", "Company", "text")
FORM_SNAP = {**SNAP, "buttons": ["Add work experience", "Next"], "inputs": [["Favorite color", "text"]]}
FP = filler.page_fingerprint(FORM_SNAP)


class Tellable(FakeSession):
    """A form page: snapshot_page gives FORM_SNAP until steps run; do_steps records them and adds a Company box."""
    def __init__(self, fail_steps=False, **kw):
        super().__init__(fields=[COLOR], **kw)
        self.steps, self.fail_steps = [], fail_steps
        self.snap = dict(FORM_SNAP)

    def snapshot_page(self, job_id):
        return dict(self.snap)

    def rescan(self, job_id):
        return [COLOR, COMPANY] if len(self.snap["inputs"]) > 1 else [COLOR]

    def do_steps(self, job_id, steps, resume_path=None):
        if self.fail_steps:
            raise ValueError("There's no “Add work experience” button on the page.")
        self.steps.append(list(steps))
        self.snap = {**FORM_SNAP, "inputs": [["Favorite color", "text"], ["Company", "text"]]}
        return "next", [COLOR, COMPANY]


def start(tmp_db, fake, profile=None):
    ids = seed(tmp_db, 1)
    runner.close()
    run = runner.start_run(1, lambda ex: None, lambda label, ftype: runner.no_ai_lookup(label, ftype),
                           profile=lambda: dict(profile or PROFILE), resume_path=lambda: None,
                           session=lambda: fake, queue=[tmp_db.get_job(ids[0])])
    return ids[0], run


def claude_says(monkeypatch, *steps, note="Adds a work entry"):
    calls = []

    def fake(snap, instruction, questions=(), keys=()):
        calls.append((instruction, dict(questions)))
        return PageSteps(steps=[PageStep(**s) for s in steps], note=note)
    monkeypatch.setattr(runner, "follow_instruction", fake)
    return calls


def test_tell_on_review_runs_steps_saves_rule_and_rereads(tmp_db, monkeypatch):
    calls = claude_says(monkeypatch, {"do": "click", "target": "Add work experience"},
                        {"do": "type", "target": "Favorite color", "value": "me@x.com"})
    fake = Tellable()
    jid, run = start(tmp_db, fake)
    wait_for(lambda: states(run).get(jid) == "ready")
    msg = run.tell(jid, "add my work experience")
    assert calls[0][0] == "add my work experience" and "Favorite color" in calls[0][1]
    assert fake.steps == [[("click", "Add work experience", None), ("type", "Favorite color", "me@x.com")]]
    rule = tmp_db.page_pattern("jobs.x.com", FP)
    assert rule["action"] == "steps" and rule["source"] == "told" and rule["note"] == "add my work experience"
    assert rule["steps"][1] == {"do": "type", "target": "Favorite color", "value": None, "profile_key": "email"}
    assert "Adds a work entry" in msg
    wait_for(lambda: states(run).get(jid) == "ready")
    assert [f.label for f in run.slot(jid).fields] == ["Favorite color", "Company"]


def test_refused_steps_run_nothing_and_save_nothing(tmp_db, monkeypatch):
    claude_says(monkeypatch, {"do": "click", "target": "Submit application"})
    fake = Tellable()
    jid, run = start(tmp_db, fake)
    wait_for(lambda: states(run).get(jid) == "ready")
    with pytest.raises(runner.NotReady, match="Submit"):
        run.tell(jid, "submit it")
    assert fake.steps == [] and tmp_db.page_pattern("jobs.x.com", FP) is None
    assert states(run)[jid] == "ready"


def test_tell_needs_a_waiting_form(tmp_db, monkeypatch):
    claude_says(monkeypatch)
    jid, run = start(tmp_db, Tellable())
    wait_for(lambda: states(run).get(jid) == "ready")
    with pytest.raises(runner.NotReady):
        run.tell(jid + 99, "x")
    with pytest.raises(runner.NotReady):
        run.tell(jid, "   ")


def test_saved_rule_replays_without_claude_once(tmp_db, monkeypatch):
    monkeypatch.setattr(runner, "follow_instruction", lambda *a, **k: pytest.fail("Claude called"))
    steps = [{"do": "click", "target": "Add work experience", "value": None, "profile_key": None},
             {"do": "type", "target": "Company", "value": None, "profile_key": "first_name"}]
    tmp_db.save_page_pattern("jobs.x.com", FP, "told", "steps", None, "add my work", steps=steps, source="told")
    fake = Tellable()
    jid, run = start(tmp_db, fake)
    wait_for(lambda: states(run).get(jid) == "ready")
    assert fake.steps == [[("click", "Add work experience", None), ("type", "Company", "Cody")]]
    assert [f.label for f in run.slot(jid).fields] == ["Favorite color", "Company"]
    assert tmp_db.page_pattern("jobs.x.com", FP)["uses"] == 1
    fake.snap = dict(FORM_SNAP)  # even if the page looks the same again, a recheck doesn't repeat it
    run.recheck(jid)
    wait_for(lambda: states(run).get(jid) == "ready")
    assert len(fake.steps) == 1


def test_failing_rule_is_forgotten(tmp_db, monkeypatch):
    tmp_db.save_page_pattern("jobs.x.com", FP, "told", "steps", None, "add",
                             steps=[{"do": "click", "target": "Add work experience", "value": None,
                                     "profile_key": None}], source="told")
    fake = Tellable(fail_steps=True)
    jid, run = start(tmp_db, fake)
    wait_for(lambda: states(run).get(jid) == "ready")
    assert tmp_db.page_pattern("jobs.x.com", FP) is None


def test_tell_on_paused_page_runs_steps_and_carries_on(tmp_db, monkeypatch):
    claude_says(monkeypatch, {"do": "click", "target": "Add work experience"})
    monkeypatch.setattr(runner, "classify_page", lambda *a, **k: (_ for _ in ()).throw(ai.AIError("off")))
    fake = Tellable()
    fake.next_page = lambda job_id: ("unknown", [])
    fake.act_on_page = lambda *a, **k: ("unknown", [])
    jid, run = start(tmp_db, fake)
    wait_for(lambda: states(run).get(jid) == "ready")
    run.save_review(jid, {f"a_{jid}_0": "blue"})
    wait_for(lambda: states(run).get(jid) == "error")
    run.tell(jid, "click add work experience")
    wait_for(lambda: states(run).get(jid) == "ready")
    assert fake.steps and tmp_db.get_job(jid)["prep_error"] is None
