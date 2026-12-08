from app import fieldfix


def test_phone_mask_counts_as_stuck():
    assert fieldfix.stuck("tel", "6315550100", "(631) 555-0100") is True
    assert fieldfix.stuck("tel", "6315550100", "") is False


def test_text_compares_letters_and_digits():
    assert fieldfix.stuck("text", "they/them", "They / them") is True
    assert fieldfix.stuck("text", "they/them", "the") is False
    assert fieldfix.stuck("textarea", "Line one\nLine two", "Line one\r\nLine two") is True


def test_dates_compare_by_date():
    assert fieldfix.stuck("date", "05/15/2027", "2027-05-15") is True
    assert fieldfix.stuck("text", "May 2027", "05/2027") is True
    assert fieldfix.stuck("text", "05/2027", "") is False
    assert fieldfix.stuck("month", "2027-05", "2027-06") is False


def test_checkbox_and_unchecked_types():
    assert fieldfix.stuck("checkbox", "Yes", "Yes") is True
    assert fieldfix.stuck("checkbox", "Yes", "") is False
    assert fieldfix.stuck("checkbox", "No", "") is True
    for t in ("select", "combobox", "listbox", "buttons", "checkbox_group", "file"):  # radios are checked now (Workday)
        assert fieldfix.stuck(t, "x", "") is None


def test_format_date():
    assert fieldfix.format_date("May 2027", "MM/YYYY") == "05/2027"
    assert fieldfix.format_date("2027-05-15", "DD.MM.YY") == "15.05.27"
    assert fieldfix.format_date("2027-05-15", "MMM D, YYYY") == "May 15, 2027"
    assert fieldfix.format_date("2027-05-15", "MMMM YYYY") == "May 2027"
    assert fieldfix.format_date("5/3/2027", "M/D/YYYY") == "5/3/2027"
    assert fieldfix.format_date("soon", "MM/YYYY") is None


def test_saved_fix_roundtrip(tmp_db):
    fieldfix.save_fix("jobs.x.com", "Start date *", "text", {"fix": "format", "pattern": "MM/YYYY"})
    assert fieldfix.saved_fix("jobs.x.com", "start date", "text") == {"fix": "format", "pattern": "MM/YYYY"}
    assert fieldfix.saved_fix("other.com", "start date", "text") is None
    row = fieldfix.field_fixes()[0]
    assert row["host"] == "jobs.x.com" and row["fix"]["pattern"] == "MM/YYYY"
    fieldfix.used_fix("jobs.x.com", "Start date", "text")
    assert fieldfix.field_fixes()[0]["uses"] == 1
    fieldfix.forget_fix("jobs.x.com", row["label_norm"], "text")
    assert fieldfix.field_fixes() == []


def test_fix_field_sends_only_this_field(tmp_db):
    from app import ai
    from app.ai_models import FieldFix
    from tests.fakeai import FakeClient
    fake = FakeClient(default=FieldFix(fix="format", pattern="MM/YYYY", note="masked month box"))
    info = {"label": "Start date", "field_type": "text", "placeholder": "MM/YYYY", "html": "<input id=sd>",
            "error": "Enter a valid date", "intended": "May 2027", "current": ""}
    got = ai.fix_field(info, client=fake)
    assert got.fix == "format" and got.pattern == "MM/YYYY"
    sent = fake.calls[0]["messages"][0]["content"]
    for want in ("Start date", "MM/YYYY", "May 2027", "<input id=sd>", "Enter a valid date"):
        assert want in sent
    assert fake.calls[0]["model"] == ai.score_model()


# ---- in a real browser ----
import shutil
from pathlib import Path

import pytest

from app import filler

FORMS = Path(__file__).parent / "fixtures" / "forms"
EXE = shutil.which("google-chrome") or shutil.which("chromium")
SD = filler.Field("#sd", "Start date", "text")
PH = filler.Field("#ph", "Phone", "tel")
NM = filler.Field("#nm", "Preferred name", "text")
CITY = filler.Field("#city", "City", "text")


@pytest.fixture
def page():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(**({"executable_path": EXE} if EXE else {}))
        pg = b.new_page()
        pg.goto((FORMS / "odd_fields.html").as_uri())
        yield pg
        b.close()


def fixer_of(*fixes):
    calls = []

    def fix(info):
        from app.ai_models import FieldFix
        calls.append(info)
        return FieldFix(**fixes[min(len(calls), len(fixes)) - 1])
    return fix, calls


def test_plain_fields_need_no_fix(tmp_db, page):
    fix, calls = fixer_of({"fix": "none"})
    assert fieldfix.set_checked(page, NM, "Sam", filler._set, fix) is None
    assert fieldfix.set_checked(page, PH, "6315550100", filler._set, fix) is None
    assert page.input_value("#ph") == "(631) 555-0100" and calls == []


def test_masked_date_learned_then_reused(tmp_db, page):
    fix, calls = fixer_of({"fix": "format", "pattern": "MM/YYYY"})
    assert fieldfix.set_checked(page, SD, "May 2027", filler._set, fix) is None
    assert page.input_value("#sd") == "05/2027"
    info = calls[0]
    assert info["placeholder"] == "MM/YYYY" and info["intended"] == "May 2027" and "Enter a valid date" in info["error"]
    assert 'id="sd"' in info["html"] and "Submit application" not in info["html"]
    assert fieldfix.saved_fix("", "Start date", "text") == {"fix": "format", "pattern": "MM/YYYY", "text": ""}
    page.reload()

    def no_claude(info):
        raise AssertionError("Claude asked again")
    assert fieldfix.set_checked(page, SD, "June 2027", filler._set, no_claude) is None
    assert page.input_value("#sd") == "06/2027" and fieldfix.field_fixes()[0]["uses"] == 1


def test_broken_rule_is_forgotten_and_relearned(tmp_db, page):
    fieldfix.save_fix("", "Start date", "text", {"fix": "format", "pattern": "YYYY-MM"})
    fix, calls = fixer_of({"fix": "format", "pattern": "MM/YYYY"})
    assert fieldfix.set_checked(page, SD, "May 2027", filler._set, fix) is None
    assert len(calls) == 1 and fieldfix.saved_fix("", "Start date", "text")["pattern"] == "MM/YYYY"


def test_search_then_pick(tmp_db, page):
    fix, calls = fixer_of({"fix": "type_pick_first", "text": "New York"})
    assert fieldfix.set_checked(page, CITY, "New York, NY", filler._set, fix) is None
    page.click("#nm")
    page.wait_for_timeout(150)
    assert page.input_value("#city") == "New York, NY"


def test_no_fix_is_a_problem_and_nothing_saved(tmp_db, page):
    fix, calls = fixer_of({"fix": "none"})
    problem = fieldfix.set_checked(page, SD, "May 2027", filler._set, fix)
    assert "Start date" in problem and fieldfix.field_fixes() == []
    assert not page.evaluate("window.clicked || window.submitted || false")


def test_claude_failure_is_a_problem(tmp_db, page):
    def broken(info):
        raise RuntimeError("network down")
    assert "Start date" in fieldfix.set_checked(page, SD, "May 2027", filler._set, broken)
    assert fieldfix.set_checked(page, SD, "May 2027", filler._set, None) is not None


def test_run_installs_and_clears_the_fixer(tmp_db):
    from app import ai, runner
    from tests.test_runner import no_ai
    run = runner.Run(1, lambda ex: None, no_ai, lambda: {}, lambda: None, session=lambda: None,
                     interpret=lambda *a: ("", ""))
    assert fieldfix._fixer["fn"] == run._fix_field
    run._stop_ai(ai.AIStop("Out of credit."))
    assert fieldfix._fixer["fn"] is None
    runner.Run(1, lambda ex: None, no_ai, lambda: {}, lambda: None, session=lambda: None)
    assert fieldfix._fixer["fn"] is None
    runner.close()


def test_format_digits():
    assert fieldfix.format_digits("631.555.0100", "(XXX) XXX-XXXX") == "(631) 555-0100"
    assert fieldfix.format_digits("+1 631 555 0100", "XXX-XXX-XXXX") == "631-555-0100"
    assert fieldfix.format_digits("6315550100", "+1 XXX-XXX-XXXX") == "+1 631-555-0100"
    assert fieldfix.format_digits("555", "XXX-XXXX") is None


def test_digits_fix_runs_and_checks(tmp_db, page):
    fieldfix.save_fix("", "Preferred name", "text", {"fix": "digits", "pattern": "(XXX) XXX-XXXX"})
    def no_claude(info):
        raise AssertionError("asked")
    assert fieldfix.set_checked(page, NM, "6315550100", filler._set, no_claude) is None
    assert page.input_value("#nm") == "(631) 555-0100"


# ---- the site's errors after Next ----
PHONE = filler.Field("#ph", "Phone", "text")
PRON = filler.Field("#pr", "Pronouns", "text")
NAME2 = filler.Field("#nm", "Preferred name", "text")


@pytest.fixture
def errpage():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(**({"executable_path": EXE} if EXE else {}))
        pg = b.new_page()
        pg.goto((FORMS / "site_errors.html").as_uri())
        yield pg
        b.close()


def test_errors_are_read_per_field(tmp_db, errpage):
    errpage.fill("#ph", "6315550100")
    errpage.fill("#nm", "Sam")
    errpage.click("#next")
    assert fieldfix.field_error(errpage, PHONE) == "Use the format (555) 555-5555"
    assert fieldfix.field_error(errpage, PRON) == "This field is required"
    assert fieldfix.field_error(errpage, NAME2) == ""
    assert fieldfix.page_alerts(errpage) == ["Please fix the errors below."]


def test_flagged_fields_fixed_or_listed(tmp_db, errpage):
    errpage.fill("#ph", "6315550100")
    errpage.fill("#nm", "Sam")
    errpage.click("#next")
    fix, calls = fixer_of({"fix": "digits", "pattern": "(XXX) XXX-XXXX"})
    pending, flagged = fieldfix.fix_flagged(errpage, [(PHONE, "6315550100"), (NAME2, "Sam"), (PRON, "")], fix)
    assert [(f.label, x["fix"]) for _, f, x in pending] == [("Phone", "digits")]
    assert errpage.input_value("#ph") == "(631) 555-0100"
    assert flagged == [("Pronouns", "This field is required")]
    assert calls[0]["error"] == "Use the format (555) 555-5555" and calls[0]["intended"] == "6315550100"
    assert fieldfix.field_fixes() == []  # saved only once Next moves


def test_broken_saved_fix_forgotten_when_flagged(tmp_db, errpage):
    fieldfix.save_fix("", "Phone", "text", {"fix": "digits", "pattern": "XXX-XXX-XXXX", "text": ""})
    errpage.fill("#ph", "631-555-0100")
    errpage.click("#next")
    pending, flagged = fieldfix.fix_flagged(errpage, [(PHONE, "6315550100")], None)
    assert pending == [] and flagged == [("Phone", "Use the format (555) 555-5555")]
    assert fieldfix.field_fixes() == []


def test_refused_next_is_noticed_without_waiting_out_the_timeout(tmp_db, errpage):
    # The site showed its errors at once; the app used to wait the full 20 seconds before calling it stuck.
    import time
    errpage.fill("#ph", "6315550100")
    t = time.time()
    outcome, _, _ = filler.next_page(errpage)
    assert outcome == "stuck" and time.time() - t < 8
