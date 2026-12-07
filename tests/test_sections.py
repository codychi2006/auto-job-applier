"""Education and Work Experience sections: helpers (pure) and filling (browser)."""
import pytest

from app import sections


@pytest.mark.parametrize("text,want", [
    ("May 2026", (5, 2026, False)), ("05/2026", (5, 2026, False)), ("2026-05", (5, 2026, False)),
    ("2026", (None, 2026, False)), ("Present", (None, None, True)), ("Expected May 2027", (5, 2027, False)),
    ("", (None, None, False)), ("Sept. 2023", (9, 2023, False)), ("current", (None, None, True)),
])
def test_parse_month_year(text, want):
    assert sections.parse_month_year(text) == want


@pytest.mark.parametrize("title,want", [
    ("B.S. Computer Science", ("B.S.", "Computer Science")),
    ("Bachelor of Science in Computer Science", ("Bachelor of Science", "Computer Science")),
    ("Ph.D., Physics", ("Ph.D.", "Physics")),
    ("Computer Science", ("", "Computer Science")),
    ("BA in Economics", ("BA", "Economics")),
])
def test_split_degree(title, want):
    assert sections.split_degree(title) == want


def test_match_close_wording():
    assert sections.similarity("Software Eng. Intern Acme", "Software Engineering Intern Acme Corp") >= 0.6
    assert sections.similarity("Barista Starbucks", "Software Engineering Intern Acme") < 0.6
    assert sections.similarity("", "anything") == 0


def _e(i, kind, title, org="", start="", end="", bullets="", on=1, **kw):
    return {"id": i, "kind": kind, "title": title, "org": org, "start": start, "end": end, "bullets": bullets,
            "skills": "", "on_resume": on, "degree": "", "field_of_study": "", "gpa": "", "location": "", **kw}


def test_entries_for():
    exps = [_e(1, "education", "B.S. Computer Science", "Stony Brook University", "Aug 2023", "May 2027", gpa="3.8"),
            _e(2, "education", "M.S. Data Science", "SBU", degree="Master of Science", field_of_study="Data Science"),
            _e(3, "work", "Software Intern", "Acme", "Jun 2025", "Present", "Built x\nShipped y", location="NYC"),
            _e(4, "work", "Old job", "Gone", on=0),
            _e(5, "project", "Job applier", ""),
            _e(6, "leadership", "President", "", ),
            _e(7, "skill", "Python")]
    edu, work, offer = sections.entries_for(exps, extras=set())
    assert [e.values["degree"] for e in edu] == ["B.S.", "Master of Science"]
    assert edu[0].values == {"school": "Stony Brook University", "degree": "B.S.", "field": "Computer Science",
                             "gpa": "3.8", "start": "Aug 2023", "end": "May 2027"}
    assert [e.values["title"] for e in work] == ["Software Intern"]
    assert work[0].present and work[0].values["description"] == "Built x\nShipped y"
    assert work[0].values["location"] == "NYC"
    assert [o["id"] for o in offer] == [5, 6]
    _, work2, _ = sections.entries_for(exps, extras={5, 6})
    proj, lead = work2[1], work2[2]
    assert proj.values["company"] == "Personal Project" and proj.note and "Personal Project" in proj.note
    assert lead.values["company"] == "President" and lead.note


# ---- browser ----
import shutil
from pathlib import Path

FORMS = Path(__file__).parent / "fixtures" / "forms"
EXE = shutil.which("google-chrome") or shutil.which("chromium")


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, **({"executable_path": EXE} if EXE else {}))
        yield b
        b.close()


@pytest.fixture
def page(browser):
    pg = browser.new_page()
    yield pg
    pg.close()


def _open(page, name="sections.html", frag=""):
    page.goto((FORMS / name).as_uri() + frag)
    page.wait_for_timeout(200)


EDU = [sections.Entry("education", {"school": "Stony Brook University", "degree": "B.S.", "field": "Computer Science",
                                    "gpa": "3.8", "start": "2023", "end": "May 2027"}, label="B.S. CS, SBU"),
       sections.Entry("education", {"school": "SBU", "degree": "Master of Science", "field": "Data Science",
                                    "gpa": "", "start": "2027", "end": "2028"}, label="M.S. DS, SBU")]
JOBS = [sections.Entry("work", {"title": "Software Engineering Intern", "company": "Acme Corp", "location": "NYC",
                                "start": "Jun 2025", "end": "Aug 2025", "description": "Built x\nShipped y"},
                       label="Software Engineering Intern, Acme Corp"),
        sections.Entry("work", {"title": "TA", "company": "SBU", "location": "", "start": "Jan 2026", "end": "Present",
                                "description": ""}, present=True, label="TA, SBU")]


def _vals(page, ids):
    return page.evaluate("ids => ids.map(i => { const e = document.getElementById(i); "
                         "return e.type === 'checkbox' ? e.checked : (e.value !== undefined && e.tagName !== 'BUTTON' ? e.value : e.innerText); })", ids)


def test_fills_two_degrees_two_jobs(page):
    _open(page)
    report = sections.fill_sections(page, EDU, JOBS)
    assert page.evaluate("() => [document.querySelectorAll('#wb .blk').length, document.querySelectorAll('#eb .blk').length]") == [2, 2]
    assert _vals(page, ["jt-1", "co-1", "lo-1", "startDatem-1", "startDatey-1", "endDatem-1", "endDatey-1", "de-1"]) == \
        ["Software Engineering Intern", "Acme Corp", "NYC", "06", "2025", "08", "2025", "Built x\nShipped y"]
    assert _vals(page, ["sc-1", "dg-1", "fs-1", "gp-1", "firstYearAttendedy-1", "lastYearAttendedy-1"]) == \
        ["Stony Brook University", "Bachelor's Degree", "Computer Science", "3.8", "2023", "2027"]
    assert _vals(page, ["dg-2", "gp-2"]) == ["Master's Degree", ""]  # no GPA in the library: left empty
    assert len(report.filled) == 4 and report.problems == []


def test_present_job(page):
    _open(page)
    sections.fill_sections(page, [], JOBS)
    assert _vals(page, ["cw-2", "endDatem-2", "endDatey-2", "startDatey-2"]) == [True, "", "", "2026"]


def test_fixes_matched_block(page):
    _open(page, frag="#prefilled")
    report = sections.fill_sections(page, [], JOBS)
    assert page.evaluate("() => document.querySelectorAll('#wb .blk').length") == 2
    assert _vals(page, ["jt-1", "startDatey-1", "de-1"]) == ["Software Eng. Intern", "2025", "Built x\nShipped y"]
    assert report.fixed == ["Software Engineering Intern, Acme Corp"]


def test_unmatched_block_reported(page):
    _open(page, frag="#barista")
    report = sections.fill_sections(page, [], JOBS[:1])
    assert _vals(page, ["jt-1", "co-1", "jt-2"]) == ["Barista", "Cafe", "Software Engineering Intern"]
    assert report.unmatched == ["Barista, Cafe"]


def test_refill_adds_nothing(page):
    _open(page)
    sections.fill_sections(page, EDU, JOBS)
    adds = page.evaluate("() => window.ADDS")
    again = sections.fill_sections(page, EDU, JOBS)
    assert page.evaluate("() => window.ADDS") == adds and again.filled == [] and again.unmatched == []
    assert again.kinds == ["education", "work"]  # Review still offers extras on this page


def test_no_sections_noop(page):
    _open(page, "greenhouse.html")
    report = sections.fill_sections(page, EDU, JOBS)
    assert report == sections.SectionReport()


def test_tag_sections_marks_fields(page):
    _open(page, frag="#prefilled")
    sections.tag_sections(page)
    assert page.evaluate("() => document.getElementById('jt-1').dataset.ajaSection") == "work"


def test_scan_marks_section_fields_and_plan_skips_them(page):
    from app import filler
    _open(page, frag="#prefilled")
    fields = filler.scan_form(page)
    assert {f.section for f in fields if f.selector.startswith("#jt") or "jt-" in f.selector} == {"work"}
    plan = filler.plan_fill(fields, {}, lambda label, ft: None)
    assert not any(q.field.section for q in plan.questions)


def test_prefill_job_returns_section_report(tmp_path, monkeypatch):
    from app import filler
    monkeypatch.setattr(filler, "account_email", lambda: "")

    def launch(p, profile_dir):
        kw = {"executable_path": EXE} if EXE else {}
        return p.chromium.launch_persistent_context(str(tmp_path / "prof"), headless=True, **kw)
    s = filler.BrowserSession(launcher=launch)
    try:
        job = {"id": 1, "url": (FORMS / "sections.html").as_uri(), "apply_url": None, "apply_mode": "auto"}
        s.open_job(job)
        problems, report = s.prefill_job(1, filler.FillPlan(), {}, None, sections=(EDU, JOBS))
        assert len(report.filled) == 4
        assert isinstance(s.prefill_job(1, filler.FillPlan(), {}, None), list)  # no sections: plain problems
    finally:
        s.close()
        s._thread.join(timeout=15)


SHORT = [sections.Entry("education", {"school": "MIT", "degree": "B.S.", "field": "Computer Science"}, label="MIT")]


def test_refill_short_school_adds_no_duplicate(page):
    _open(page)
    sections.fill_sections(page, SHORT, [])
    again = sections.fill_sections(page, SHORT, [])
    assert page.evaluate("() => window.ADDS") == 1 and again.unmatched == [] and again.filled == []


def test_workday_chip_values_count_as_filled(page):
    _open(page, frag="#chips")
    entry = [sections.Entry("education", {"school": "Massachusetts Institute of Technology", "degree": "B.S.",
                                          "field": "Computer Science"}, label="MIT")]
    report = sections.fill_sections(page, entry, [])
    assert page.evaluate("() => window.ADDS") == 0 and report.unmatched == [] and report.filled == []
    assert page.evaluate("() => window.TYPED || 0") == 0  # chip boxes never typed into


def test_heading_without_entry_blocks_is_not_a_section(page):
    from app import filler
    _open(page, "heading_no_blocks.html")
    report = sections.fill_sections(page, EDU, JOBS)
    assert report == sections.SectionReport() and page.evaluate("() => window.ADDS || 0") == 0
    assert all(f.section == "" for f in filler.scan_form(page))


def test_add_click_failure_is_a_problem_not_a_crash(page):
    _open(page)
    page.evaluate("() => document.querySelectorAll('[data-automation-id=Add]').forEach(b => b.disabled = true)")
    report = sections.fill_sections(page, SHORT, [])
    assert any("MIT" in p for p in report.problems)


# ---- Skills ----
def _skill(i, skills, kind="skill", bullets="", on=1):
    return {"id": i, "kind": kind, "title": "Skills", "org": "", "start": "", "end": "", "bullets": bullets,
            "skills": skills, "on_resume": on}


def test_skills_for_uses_the_skills_entry():
    rows = [_skill(1, "Python, Java", bullets="Languages: SQL, Python\nTools: Git"),
            _skill(2, "React", kind="work"), _skill(3, "Rust", on=0)]
    assert sections.skills_for(rows) == ["Python", "Java", "SQL", "Git"]


def test_skills_for_falls_back_to_entry_skills():
    rows = [_skill(1, "React, Python", kind="work"), _skill(2, "python; Go", kind="project")]
    assert sections.skills_for(rows) == ["React", "Python", "Go"]


def _chips(page):
    return page.evaluate("() => Array.from(document.querySelectorAll('[data-automation-id=selectedItem]')).map(x => x.innerText)")


def test_adds_skills_by_search_and_click(page):
    _open(page, "skills.html", "#python")
    report = sections.fill_sections(page, [], [], ["Python", "Java", "SQL", "Rust"])
    assert _chips(page) == ["Python", "Java", "SQL"]
    assert page.evaluate("() => window.CLICKS") == ["Java", "SQL"]  # Python already there: never clicked
    assert report.skills_added == ["Java", "SQL"] and report.skills_missing == ["Rust"] and "skills" in report.kinds


def test_skills_all_added_when_the_list_stays_open(page):
    """Workday keeps the result list open after a pick and Enter then only closes it: every skill still gets added,
    not every other one."""
    _open(page, "skills_sticky.html")
    report = sections.fill_sections(page, [], [], ["Python", "Java", "SQL", "React", "Git"])
    assert _chips(page) == ["Python", "Java", "SQL", "React", "Git"]
    assert report.skills_added == ["Python", "Java", "SQL", "React", "Git"] and report.skills_missing == []


def test_skills_refill_adds_nothing(page):
    _open(page, "skills.html")
    sections.fill_sections(page, [], [], ["Java"])
    again = sections.fill_sections(page, [], [], ["Java"])
    assert _chips(page) == ["Java"] and again.skills_added == []


def test_skills_text_box_filled_when_empty(page):
    _open(page, "skills_text.html")
    sections.fill_sections(page, [], [], ["Python", "Java"])
    assert page.input_value("#sk") == "Python, Java"
    page.fill("#sk", "C++")
    sections.fill_sections(page, [], [], ["Python", "Java"])
    assert page.input_value("#sk") == "C++"


def test_skills_box_not_asked_as_a_question(page):
    from app import filler
    _open(page, "skills.html")
    fields = filler.scan_form(page)
    assert {f.label: f.section for f in fields} == {"First Name": "", "Type to Add Skills": "skills"}
    plan = filler.plan_fill(fields, {}, lambda label, ft: None)
    assert [q.field.label for q in plan.questions] == ["First Name"]


@pytest.mark.parametrize("mine,theirs,same", [
    ("C++", "C++ Programming Language", True), ("C", "C (Programming Language)", True),
    ("HTML/CSS", "CSS HTML", True), ("Express", "Express.js", True), ("React.js", "React", True),
    ("postgres", "PostgreSQL", False), ("Java", "JavaScript", False), ("C", "C#", False),
    ("React", "React Native", False), ("Git", "GitHub", False), ("Python", "python", True),
])
def test_same_skill(mine, theirs, same):
    assert sections.same_skill(mine, theirs) is same


def test_skill_added_under_the_sites_name(page):
    _open(page, "skills.html")
    report = sections.fill_sections(page, [], [], ["C++", "Java"])
    assert _chips(page) == ["C++ Programming Language", "Java"]
    assert report.skills_added == ["C++ (as “C++ Programming Language”)", "Java"]
    again = sections.fill_sections(page, [], [], ["C++"])
    assert again.skills_added == [] and _chips(page) == ["C++ Programming Language", "Java"]


# ---- real Workday "My Experience" layout ----
WD_JOB = [sections.Entry("work", {"title": "Software Engineering Intern", "company": "Acme Corp", "location": "NYC",
                                  "start": "2024-06", "end": "2024-08", "description": "Built things"}, label="Intern, Acme")]
SITES = [sections.Entry("websites", {"url": "https://linkedin.com/in/someone"}, label="https://linkedin.com/in/someone"),
         sections.Entry("websites", {"url": "https://github.com/someone"}, label="https://github.com/someone")]


def test_workday_empty_work_section_gets_entries(page):
    _open(page, "workday_myexp.html")
    report = sections.fill_sections(page, [], WD_JOB)
    assert report.filled == ["Intern, Acme"] and "work" in report.kinds
    assert _vals(page, ["wj-1", "wc-1", "wl-1", "startDatem-1", "startDatey-1", "endDatem-1", "endDatey-1", "wd-1"]) == \
        ["Software Engineering Intern", "Acme Corp", "NYC", "06", "2024", "08", "2024", "Built things"]
    assert page.evaluate("() => window.CERT || 0") == 0  # other sections' Add buttons never pressed


def test_workday_websites_filled_once(page):
    _open(page, "workday_myexp.html")
    sections.fill_sections(page, [], [], None, SITES)
    assert _vals(page, ["ws-1", "ws-2"]) == ["https://linkedin.com/in/someone", "https://github.com/someone"]
    again = sections.fill_sections(page, [], [], None, SITES)
    assert again.filled == [] and page.evaluate("() => window.ADDS") == 2


def test_websites_for_profile():
    got = sections.websites_for({"linkedin": "linkedin.com/in/someone", "github": "", "website": "https://me.dev"})
    assert [e.values["url"] for e in got] == ["linkedin.com/in/someone", "https://me.dev"]


def test_workday_resume_box_is_the_resume(page):
    from app import filler
    _open(page, "workday_myexp.html")
    plan = filler.plan_fill(filler.scan_form(page), {}, lambda label, ft: None)
    assert plan.resume_selector


def test_workday_resume_already_uploaded_is_skipped(page):
    from app import filler
    _open(page, "workday_myexp.html", "#uploaded")
    fields = filler.scan_form(page)
    f = next(f for f in fields if f.field_type == "file")
    assert f.value == "Resume.pdf"
    assert filler.plan_fill(fields, {}, lambda label, ft: None).resume_selector is None


def test_section_that_draws_late_still_filled(page):
    _open(page, frag="#late")
    report = sections.fill_sections(page, SHORT, [])
    assert report.filled == ["MIT"] and page.input_value("#sc-1") == "MIT"


def test_fill_wiped_by_a_rerender_is_redone(page):
    _open(page, frag="#wipe")
    sections.fill_sections(page, SHORT, [])
    page.wait_for_timeout(800)
    assert page.input_value("#sc-1") == "MIT" and page.evaluate("() => window.ADDS") == 1


def test_section_found_but_library_empty_says_so(page):
    _open(page)
    report = sections.fill_sections(page, [], [], None, None)
    assert any("Education" in n and "Library" in n for n in report.notes)
    assert any("Work Experience" in n for n in report.notes)


def test_skill_ai_pick_adds_chip(page):
    from app import filler
    seen = []
    filler.set_choice_picker(lambda q, a, o, strict=False: seen.append((a, list(o), strict)) or "PostgreSQL")
    try:
        _open(page, "skills.html")
        report = sections.fill_sections(page, [], [], ["Postgres"])
    finally:
        filler.set_choice_picker(None)
    assert _chips(page) == ["PostgreSQL"]
    assert report.skills_added == ["Postgres (as “PostgreSQL”)"]
    assert seen == [("Postgres", ["PostgreSQL"], True)]


def test_skill_ai_none_reports_missing(page):
    from app import filler
    filler.set_choice_picker(lambda q, a, o, strict=False: None)
    try:
        _open(page, "skills.html")
        report = sections.fill_sections(page, [], [], ["Postgres"])
    finally:
        filler.set_choice_picker(None)
    assert _chips(page) == [] and report.skills_missing == ["Postgres"]


CONTROLLED_DATES = """
// Like Workday's date sections: only typed digits stick, a pasted value is thrown away.
document.addEventListener('keydown', e => {
  const el = e.target;
  if (!el.matches || !el.matches('[data-automation-id^="dateSection"]')) return;
  if (/^\\d$/.test(e.key)) { e.preventDefault(); el._v = ((el._v || '') + e.key).slice(/Year/.test(el.dataset.automationId) ? -4 : -2); el.value = el._v; }
}, true);
document.addEventListener('input', e => {
  const el = e.target;
  if (el.matches && el.matches('[data-automation-id^="dateSection"]')) el.value = el._v || '';
}, true);
"""


def test_workday_dates_are_typed_not_pasted(page):
    page.add_init_script(CONTROLLED_DATES)
    _open(page, "workday_myexp.html")
    sections.fill_sections(page, [], WD_JOB)
    assert _vals(page, ["startDatem-1", "startDatey-1", "endDatem-1", "endDatey-1"]) == ["06", "2024", "08", "2024"]
