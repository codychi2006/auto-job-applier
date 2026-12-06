import shutil
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from app import filler
from app.answers import Lookup

FORMS = Path(__file__).parent / "fixtures" / "forms"
PROFILE = {"first_name": "Jordan", "last_name": "Doe", "email": "j@example.com", "phone": "555-0100",
           "linkedin": "https://linkedin.com/in/jd", "school": "Stony Brook University"}


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        exe = shutil.which("google-chrome") or shutil.which("chromium")
        b = p.chromium.launch(headless=True, executable_path=exe) if exe else p.chromium.launch(headless=True)
        yield b
        b.close()


@pytest.fixture
def page(browser):
    pg = browser.new_page()
    yield pg
    pg.close()


def unknown(text, ftype):
    kind = "writing" if ftype == "textarea" else "short"
    return Lookup(None, kind, None, False)


def test_scan_greenhouse_fields(page):
    page.goto((FORMS / "greenhouse.html").as_uri())
    fields = filler.scan_form(page)
    labels = [f.label for f in fields]
    assert "First Name" in labels[0]
    assert any("authorized" in l for l in labels)
    assert not any(f.field_type in ("submit", "hidden", "button") for f in fields)
    sel = next(f for f in fields if "authorized" in f.label)
    assert sel.field_type == "select" and sel.options == ["Yes", "No"]


def test_scan_generic_labels(page):
    page.goto((FORMS / "generic.html").as_uri())
    labels = {f.label for f in filler.scan_form(page)}
    assert {"Full name", "Email address", "University", "Will you require visa sponsorship?"} <= labels


def test_plan_fill_maps_profile(page):
    page.goto((FORMS / "greenhouse.html").as_uri())
    plan = filler.plan_fill(filler.scan_form(page), PROFILE, lookup=unknown)
    known_labels = {f.label for f in plan.known_fields}
    assert {"First Name", "Last Name", "Email", "Phone", "LinkedIn Profile"} <= known_labels
    qs = [q.field.label for q in plan.questions]
    assert any("authorized" in q for q in qs) and any("Why do you want" in q for q in qs)
    assert not any("Resume" in q for q in qs)


def test_plan_full_name_combines(page):
    page.goto((FORMS / "generic.html").as_uri())
    plan = filler.plan_fill(filler.scan_form(page), PROFILE, lookup=unknown)
    assert "Jordan Doe" in plan.known.values()


def test_fill_never_clicks_submit(page, tmp_path):
    page.goto((FORMS / "greenhouse.html").as_uri())
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4 x")
    plan = filler.plan_fill(filler.scan_form(page), PROFILE, lookup=unknown)
    answers = {q.field.selector: ("Yes" if q.field.field_type == "select" else "Because I love it.")
               for q in plan.questions}
    filler.fill(page, plan, answers, resume_path=resume, drafted={plan.questions[-1].field.selector})
    assert page.evaluate("window.submitted === true") is False
    assert page.evaluate("window.clicked === true") is False
    assert page.input_value("#first_name") == "Jordan"
    assert page.eval_on_selector("#q2", "e => e.options[e.selectedIndex].text") == "Yes"
    assert page.input_value("#q3") == "Because I love it."


def test_upload_resume(page, tmp_path):
    page.goto((FORMS / "greenhouse.html").as_uri())
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4 x")
    plan = filler.plan_fill(filler.scan_form(page), PROFILE, lookup=unknown)
    filler.fill(page, plan, {}, resume_path=resume)
    assert page.eval_on_selector("#resume", "e => e.files.length") == 1
    assert page.eval_on_selector("#cover_letter", "e => e.files.length") == 0


def test_radio_answer(page, tmp_path):
    page.goto((FORMS / "generic.html").as_uri())
    plan = filler.plan_fill(filler.scan_form(page), PROFILE, lookup=unknown)
    q = next(q for q in plan.questions if "sponsorship" in q.field.label)
    filler.fill(page, plan, {q.field.selector: "No"}, resume_path=None)
    assert page.is_checked("input[name=spons][value=no]")


def test_drafted_answers_highlighted(page):
    page.goto((FORMS / "greenhouse.html").as_uri())
    plan = filler.plan_fill(filler.scan_form(page), PROFILE, lookup=unknown)
    filler.fill(page, plan, {"#q3": "Draft"}, resume_path=None, drafted={"#q3"})
    assert "rgb(255, 204, 0)" in page.eval_on_selector("#q3", "e => getComputedStyle(e).outlineColor")


def test_blocked_job_is_manual():
    assert filler.is_manual({"url": "https://www.linkedin.com/jobs/view/1", "apply_url": None})
    assert not filler.is_manual({"url": "https://boards.greenhouse.io/a/jobs/1", "apply_url": None})
    assert filler.is_manual({"url": "https://x.com", "apply_url": None, "apply_mode": "manual"})


def _pq(sel, label, ftype, lookup, no_memory=False):
    return filler.PlanQuestion(filler.Field(sel, label, ftype), lookup, no_memory=no_memory)


def test_prefill_values_rules():
    plan = filler.FillPlan(
        known={"#fn": "Jordan"}, known_fields=[filler.Field("#fn", "First Name", "text")],
        questions=[
            _pq("#t", "Pronouns", "text", Lookup(1, "short", "they/them", False)),
            _pq("#s", "Authorized?", "select", Lookup(2, "short", "Yes", False)),
            _pq("#sa", "Sponsorship?", "select", Lookup(3, "short", "No", True)),
            _pq("#w", "Why us?", "textarea", Lookup(4, "writing", "Because rockets", False)),
            _pq("#nm", "q_123", "text", Lookup(None, "short", None, False), no_memory=True),
            _pq("#new", "Favorite color", "text", Lookup(None, "short", None, False)),
        ])
    assert filler.prefill_values(plan) == {"#fn": "Jordan", "#t": "they/them", "#sa": "No", "#w": "Because rockets"}


def test_read_and_clear_values(page):
    page.goto((FORMS / "greenhouse.html").as_uri())
    fields = [f for f in filler.scan_form(page) if f.selector in ("#first_name", "#q3", "#q2")]
    page.fill("#first_name", "Jo")
    page.fill("#q3", "Hello")
    vals = filler.read_values(page, fields)
    assert vals["#first_name"] == "Jo" and vals["#q3"] == "Hello" and vals["#q2"] == ""
    filler.clear_values(page, [f for f in fields if f.selector == "#q3"])
    assert page.input_value("#q3") == "" and page.input_value("#first_name") == "Jo"


def test_prefill_job_never_clicks_submit(tmp_path, browser):
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4 x")
    pg = browser.new_page()
    pg.goto((FORMS / "greenhouse.html").as_uri())
    plan = filler.plan_fill(filler.scan_form(pg), PROFILE, lookup=unknown)
    s = filler.BrowserSession.__new__(filler.BrowserSession)
    s._pages = {7: pg}
    s.call = lambda fn, timeout=90: fn(None)
    s.prefill_job(7, plan, {"#q3": "Prefilled"}, resume)
    assert pg.input_value("#q3") == "Prefilled" and pg.eval_on_selector("#resume", "e => e.files.length") == 1
    assert pg.evaluate("window.submitted === true") is False and pg.evaluate("window.clicked === true") is False
    assert s.read_job(7, [plan.questions[-1].field]) == {"#q3": "Prefilled"}
    s.clear_job(7, [plan.questions[-1].field])
    assert pg.input_value("#q3") == ""
    pg.close()
    import pytest as _p
    with _p.raises(RuntimeError, match="tab was closed"):
        s.read_job(7, [plan.questions[-1].field])


def test_phone_number_only_goes_in_the_phone_number_field():
    p = {"phone": "646-555-0100"}
    assert filler._profile_value("Phone Number", p) == "646-555-0100"
    assert filler._profile_value("Mobile Phone", p) == "646-555-0100"
    for label in ("Phone Extension", "Extension", "Country Phone Code", "Phone Device Type"):
        assert filler._profile_value(label, p) is None, label
