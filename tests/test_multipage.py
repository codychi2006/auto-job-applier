"""Multi-page applications: fill each page, move on with Next, stop at the submit page. Required vs optional."""
import shutil
from pathlib import Path

import pytest

from app import filler, runner
from app.filler import Field
from tests.test_runner import COLOR, WHY, FakeSession, make_run, seed, states, wait_for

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


def _job(frag=""):
    return {"id": 1, "url": (FORMS / "multipage.html").as_uri() + frag, "apply_url": None, "apply_mode": "auto"}


def test_walks_pages_and_stops_before_submit(session):
    fields = session.open_job(_job())
    req = {f.label: f.required for f in fields}
    assert req == {"Given Name(s)": True, "Middle name": False, "How did you hear about us?": True}
    outcome, fields = session.next_page(1)
    assert outcome == "next" and [f.label for f in fields] == ["Why do you want to work here?"]
    outcome, fields = session.next_page(1)
    assert outcome == "final" and fields == []
    assert session.call(lambda ctx: session._pages[1].evaluate("() => window.SUBMITTED || 0")) == 0


def test_stuck_when_site_rejects_page(session):
    session.open_job(_job("#stuck"))
    assert session.next_page(1)[0] == "stuck"


def test_one_page_form_with_submit_is_final(session):
    session.open_job({"id": 1, "url": (FORMS / "greenhouse.html").as_uri(), "apply_url": None, "apply_mode": "auto"})
    assert session.next_page(1)[0] in ("final", "none")


def test_unrecognized_page_is_unknown(session):
    """A sign-in step with only an email box and a "Sign in" button is neither a next page nor the end."""
    session.open_job({"id": 1, "url": (FORMS / "email_gate.html").as_uri(), "apply_url": None, "apply_mode": "auto"})
    outcome, fields = session.next_page(1)
    assert outcome == "next" and [f.label for f in fields] == ["Email"]
    assert session.next_page(1)[0] == "unknown"
    assert session.call(lambda ctx: session._pages[1].evaluate("() => window.SIGNED || 0")) == 0


def test_unreadable_page_is_unknown(monkeypatch):
    monkeypatch.setattr(filler, "_next_info", lambda page: None)
    assert filler.next_page(object())[0] == "unknown"


class Pages(FakeSession):
    def __init__(self, steps, **kw):
        super().__init__(**kw)
        self.steps = list(steps)

    def next_page(self, job_id):
        return self.steps.pop(0)


def test_runner_prepares_each_page_then_finishes(tmp_db):
    ids = seed(tmp_db, 1)
    fake = Pages([("next", [Field("#n", "Notice period", "text", required=True)]), ("final", [])], fields=[COLOR])
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.save_review(ids[0], {f"a_{ids[0]}_0": "blue"})
    wait_for(lambda: states(run).get(ids[0]) == "ready" and run.slot(ids[0]).page == 2)
    assert [q.field.label for q in run.slot(ids[0]).plan.questions] == ["Notice period"]
    run.save_review(ids[0], {f"a_{ids[0]}_0": "2 weeks"})
    wait_for(lambda: states(run).get(ids[0]) == "done")
    assert run.slot(ids[0]).note == runner.FINAL_PAGE


def test_runner_stuck_page_goes_to_later(tmp_db):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, Pages([("stuck", [])], fields=[COLOR]))
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.save_review(ids[0], {f"a_{ids[0]}_0": "blue"})
    wait_for(lambda: tmp_db.get_job(ids[0])["prep_error"] == runner.NEXT_STUCK)


def test_runner_unexpected_page_never_done(tmp_db):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, Pages([("unknown", [])], fields=[COLOR]))
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.save_review(ids[0], {f"a_{ids[0]}_0": "blue"})
    wait_for(lambda: tmp_db.get_job(ids[0])["prep_error"] == runner.UNEXPECTED_PAGE)
    assert states(run)[ids[0]] == "error"
    assert "Continue" in runner.UNEXPECTED_PAGE


def test_review_separates_required_and_optional(tmp_db, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from tests.test_web import wait_review
    req = Field("#r", "Are you authorized to work in the US?", "text", required=True)
    opt = Field("#o", "Pronouns", "text", required=False)
    ids = seed(tmp_db, 1)
    make_run(tmp_db, ids, 1, FakeSession(fields=[req, opt]))
    html = wait_review(TestClient(app), ids[0]).text
    assert html.index("Required") < html.index("authorized") < html.index("Optional") < html.index("Pronouns")
    assert f'name="a_{ids[0]}_1"' in html  # keys keep the original question order


class Unpicked(FakeSession):
    def fill_job(self, job_id, plan, values, resume_path, cover=None, drafted=None):
        return ["Couldn't pick “X” for “Degree”."]


def test_page_with_unpicked_dropdown_waits_for_c(tmp_db):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, Unpicked(fields=[COLOR]))
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.save_review(ids[0], {f"a_{ids[0]}_0": "blue"})
    wait_for(lambda: "Degree" in (tmp_db.get_job(ids[0])["prep_error"] or ""))
    assert "Continue" in tmp_db.get_job(ids[0])["prep_error"]


def test_keeps_going_past_loading_gaps_to_the_last_page(session):
    """Workday clears the page and spins between steps, then draws buttons before questions: every page is still
    found, none is skipped, and it stops at Review without submitting."""
    session.open_job({"id": 1, "url": (FORMS / "multipage_slow.html").as_uri(), "apply_url": None,
                      "apply_mode": "auto"})
    seen = []
    for _ in range(4):
        outcome, fields = session.next_page(1)
        seen.append((outcome, [f.label for f in fields]))
    assert seen == [("next", ["School"]), ("next", ["Why do you want to work here?"]),
                    ("next", ["Veteran status"]), ("final", [])]
    assert session.call(lambda ctx: session._pages[1].evaluate("() => window.SUBMITTED || 0")) == 0


# ---- Education / Work Experience sections ----
def _exp(kind, title, org, **kw):
    return {"kind": kind, "title": title, "org": org, "start": "2023-09", "end": "2027-05", "bullets": "",
            "skills": "", "on_resume": 1, **kw}


class Sections(FakeSession):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.sections = []

    def prefill_job(self, job_id, plan, values, resume_path, sections=None):
        self.sections.append(("prefill", sections))
        return super().prefill_job(job_id, plan, values, resume_path)

    def fill_job(self, job_id, plan, values, resume_path, cover=None, drafted=None, sections=None):
        self.sections.append(("fill", sections))
        return super().fill_job(job_id, plan, values, resume_path, cover, drafted)


def test_section_fields_not_asked(tmp_db):
    f = Field("#jt", "Job Title", "text", section="work")
    plan = filler.plan_fill([f, COLOR], {}, lambda label, ft: runner.no_ai_lookup(label, ft))
    assert [q.field.label for q in plan.questions] == [COLOR.label] and "#jt" not in plan.known


def test_prefill_passes_entries(tmp_db):
    tmp_db.save_experience(_exp("education", "B.S. Computer Science", "Stony Brook University"))
    tmp_db.save_experience(_exp("work", "Software Engineering Intern", "Acme"))
    tmp_db.save_experience(_exp("project", "Job bot", ""))
    ids = seed(tmp_db, 1)
    fake = Sections(fields=[COLOR])
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    kind, (edu, work, *_) = fake.sections[0]
    assert kind == "prefill"
    assert len(edu) == 1 and [e.values["title"] for e in work] == ["Software Engineering Intern"]


def test_ticked_extra_filled_on_save(tmp_db):
    tmp_db.save_experience(_exp("work", "Software Engineering Intern", "Acme"))
    pid = tmp_db.save_experience(_exp("project", "Job bot", ""))
    ids = seed(tmp_db, 1)
    fake = Sections(fields=[COLOR])
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.save_review(ids[0], {f"a_{ids[0]}_0": "blue", f"extra_{pid}": "on"})
    wait_for(lambda: any(k == "fill" for k, _ in fake.sections))
    _, (edu, work, *_) = next(s for s in fake.sections if s[0] == "fill")
    assert edu == [] and [e.values["title"] for e in work] == ["Job bot"]
    assert work[0].values["company"] == "Personal Project"
    assert run.slot(ids[0]).extras == {pid}


def test_old_sessions_without_sections_still_work(tmp_db):
    tmp_db.save_experience(_exp("work", "Software Engineering Intern", "Acme"))
    ids = seed(tmp_db, 1)
    fake = FakeSession(fields=[COLOR])  # its prefill_job/fill_job take no sections and return None
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.save_review(ids[0], {f"a_{ids[0]}_0": "blue"})
    wait_for(lambda: states(run).get(ids[0]) in ("next page", "done", "ready") and fake.filled)
    assert run.slot(ids[0]).sections is None


class ResumeOnly(Pages):
    def __init__(self, steps, **kw):
        super().__init__(steps, **kw)
        self.resumes, self.opened_with = [], []

    def open_job(self, job, prefer_autofill=False):
        self.opened_with.append(prefer_autofill)
        return super().open_job(job)

    def prefill_job(self, job_id, plan, values, resume_path):
        self.resumes.append(resume_path)
        return super().prefill_job(job_id, plan, values, resume_path)


def test_resume_only_page_skips_review(tmp_db, tmp_path):
    cv = tmp_path / "cv.pdf"
    cv.write_bytes(b"%PDF")
    ids = seed(tmp_db, 1)
    fake = ResumeOnly([("next", [COLOR]), ("final", [])], fields=[Field("#cv", "Resume", "file")])
    runner.close()
    seen = []
    run = runner.start_run(1, lambda exclude: None if ids[0] in exclude else tmp_db.get_job(ids[0]), runner.no_ai_lookup,
                           profile=lambda: {}, resume_path=lambda: str(cv), session=lambda: fake)
    wait_for(lambda: (seen.append((run.slot(ids[0]).state, run.slot(ids[0]).page)) or True)
             and states(run).get(ids[0]) == "ready" and run.slot(ids[0]).page == 2)
    assert fake.opened_with == [True] and fake.resumes[0] == str(cv)
    assert ("ready", 1) not in seen
    assert [q.field.label for q in run.slot(ids[0]).plan.questions] == [COLOR.label]


def test_page_with_sections_and_resume_moves_on(tmp_db, tmp_path):
    from app.sections import SectionReport
    cv = tmp_path / "cv.pdf"
    cv.write_bytes(b"%PDF")

    class WithSections(ResumeOnly):
        def prefill_job(self, job_id, plan, values, resume_path, sections=None):
            super().prefill_job(job_id, plan, values, resume_path)
            return [], SectionReport(kinds=["work"], filled=["Intern, Acme"])
    ids = seed(tmp_db, 1)
    fake = WithSections([("final", [])], fields=[Field("#cv", "Resume", "file")])
    runner.close()
    run = runner.start_run(1, lambda exclude: None if ids[0] in exclude else tmp_db.get_job(ids[0]), runner.no_ai_lookup,
                           profile=lambda: {}, resume_path=lambda: str(cv), session=lambda: fake)
    wait_for(lambda: states(run).get(ids[0]) == "done")  # filled from the library: nothing for C to add
    assert run.slot(ids[0]).auto_pages == [1]


def test_ticked_extras_remembered_on_try_again(tmp_db):
    pid = tmp_db.save_experience(_exp("project", "Job bot", ""))
    ids = seed(tmp_db, 1)
    fake = Sections(fields=[COLOR])
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.save_review(ids[0], {f"a_{ids[0]}_0": "blue", f"extra_{pid}": "on"})
    wait_for(lambda: any(k == "fill" for k, _ in fake.sections))
    fake2 = Sections(fields=[COLOR])
    run2 = make_run(tmp_db, ids, 1, fake2)  # Try again / Continue start over with a fresh slot
    wait_for(lambda: bool(fake2.sections))  # "blue" is trusted now, so the page may go straight on
    assert run2.slot(ids[0]).extras == {pid}
    _, (edu, work, *_) = fake2.sections[0]
    assert [e.values["title"] for e in work] == ["Job bot"]


def test_prefill_passes_resume_skills(tmp_db):
    tmp_db.save_experience(_exp("skill", "Skills", "", skills="Python, Java"))
    ids = seed(tmp_db, 1)
    fake = Sections(fields=[COLOR])
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    assert fake.sections[0][1][2] == ["Python", "Java"]


def test_prefill_passes_profile_websites(tmp_db):
    ids = seed(tmp_db, 1)
    fake = Sections(fields=[COLOR])
    runner.close()
    run = runner.start_run(1, lambda exclude: None if ids[0] in exclude else tmp_db.get_job(ids[0]), runner.no_ai_lookup,
                           profile=lambda: {"github": "https://github.com/someone"}, resume_path=lambda: None,
                           session=lambda: fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    assert [e.values["url"] for e in fake.sections[0][1][3]] == ["https://github.com/someone"]
