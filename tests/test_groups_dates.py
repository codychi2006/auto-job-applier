"""Checkbox groups (one multi-select question) and date boxes (Workday's split day/month/year, browser date)."""
import shutil
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from app import filler
from app.answers import Lookup

FORMS = Path(__file__).parent / "fixtures" / "forms"
URL = (FORMS / "workday_questions.html").as_uri()
ALL = ['Atlanta, GA', 'Bellevue, WA', 'Chicago, IL', 'Dallas, TX', 'Denver, CO', 'Kansas City, MO',
       'New York, NY', 'Overland Park, KS', 'Seattle, WA', 'Remote']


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
    return Lookup(None, "short", None, False)


def by_label(fields, part):
    return next(f for f in fields if part in f.label)


# ---- checkbox groups ----
def test_group_is_one_question_with_legend(page):
    page.goto(URL)
    fields = filler.scan_form(page)
    g = by_label(fields, "relocating")
    assert g.field_type == "checkbox_group" and g.required
    assert g.label == "Are you interested in relocating? If so, where?"
    assert not any(f.label in ALL for f in fields)  # the options are not questions of their own
    assert by_label(fields, "privacy").field_type == "checkbox"  # a lone checkbox stays one


def test_enrich_reads_every_option_of_a_virtual_list(page):
    page.goto(URL)
    fields = filler.enrich_options(page, filler.scan_form(page))
    assert by_label(fields, "relocating").options == ALL


def test_fill_ticks_picks_including_rows_not_drawn_yet(page):
    page.goto(URL)
    fields = filler.enrich_options(page, filler.scan_form(page))
    plan = filler.plan_fill(fields, {}, lookup=unknown)
    g = next(q.field for q in plan.questions if q.field.field_type == "checkbox_group")
    filler.fill(page, plan, {g.selector: "Atlanta, GA; Seattle, WA; Remote"})
    assert page.evaluate("picked()") == ["Atlanta, GA", "Seattle, WA", "Remote"]


def test_already_ticked_group_is_left_alone(page):
    page.add_init_script("window.PRECHECK = ['Remote']")
    page.goto(URL)
    fields = filler.enrich_options(page, filler.scan_form(page))  # "Remote" is below the drawn rows
    plan = filler.plan_fill(fields, {}, lookup=unknown)
    assert "relocating" in " ".join(f.label for f in plan.already)
    assert not any(q.field.field_type == "checkbox_group" for q in plan.questions)


def test_read_current_gives_ticked_options(page):
    page.goto(URL)
    fields = filler.enrich_options(page, filler.scan_form(page))
    g = by_label(fields, "relocating")
    filler._set(page, g, "Denver, CO; Remote")
    assert filler.read_current(page, [g])[g.selector] == "Denver, CO; Remote"


def test_saved_group_answer_maps_onto_this_forms_options():
    f = filler.Field("#g", "Where?", "checkbox_group", options=["Seattle, WA", "Remote (US)"])
    q = filler.PlanQuestion(f, Lookup(1, "choice", "Seattle; Boston; Remote", True))
    filler.fit_lookup(q)
    assert q.lookup.answer == "Seattle, WA; Remote (US)" and q.lookup.auto


def test_saved_group_answer_with_nothing_matching_is_dropped():
    f = filler.Field("#g", "Where?", "checkbox_group", options=["Seattle, WA"])
    q = filler.PlanQuestion(f, Lookup(1, "choice", "Boston", True))
    filler.fit_lookup(q)
    assert q.lookup.answer is None and not q.lookup.auto


# ---- dates ----
def test_split_date_is_one_question(page):
    page.goto(URL)
    fields = filler.scan_form(page)
    assert not any(f.label in ("Day", "Month", "Year") for f in fields)
    d = by_label(fields, "available to start")
    assert d.field_type == "date_parts" and d.parts == "DMY" and d.required
    assert by_label(fields, "graduation").parts == "MY"


@pytest.mark.parametrize("text,want", [
    ("15/05/2027", (15, 5, 2027)), ("2027-05-15", (15, 5, 2027)), ("May 15, 2027", (15, 5, 2027)),
    ("15 May 2027", (15, 5, 2027)), ("05/2027", (None, 5, 2027)), ("May 2027", (None, 5, 2027)),
    ("2027", (None, None, 2027)), ("soon", (None, None, None)),
])
def test_parse_date(text, want):
    assert filler.parse_date(text) == want


def test_parse_date_follows_the_boxes_order_when_ambiguous():
    assert filler.parse_date("03/04/2027", order="DMY") == (3, 4, 2027)
    assert filler.parse_date("03/04/2027", order="MDY") == (4, 3, 2027)


def test_fill_types_into_split_date_boxes(page):
    page.goto(URL)
    fields = filler.scan_form(page)
    d, g = by_label(fields, "available to start"), by_label(fields, "graduation")
    filler._set(page, d, "2027-05-15")
    filler._set(page, g, "May 2027")
    vals = page.evaluate("['d-day','d-month','d-year','g-month','g-year'].map(i => document.getElementById(i).value)")
    assert vals == ["15", "05", "2027", "05", "2027"]
    assert filler.read_current(page, [d])[d.selector] == "15/05/2027"


def test_profile_grad_date_fills_split_graduation_date(page):
    page.goto(URL)
    plan = filler.plan_fill(filler.scan_form(page), {"grad_date": "May 2027"}, lookup=unknown)
    assert "Expected graduation date" in [f.label for f in plan.known_fields]
    filler.fill(page, plan, {})
    assert page.evaluate("[document.getElementById('g-month').value, document.getElementById('g-year').value]") == ["05", "2027"]


def test_browser_date_box_takes_any_spelling(page):
    page.goto(URL)
    d = by_label(filler.scan_form(page), "Earliest start")
    assert d.field_type == "date"
    filler._set(page, d, "15/05/2027")
    assert page.input_value("#native") == "2027-05-15"


def test_group_and_date_questions_are_short_answers():
    from app.answers import rule_kind
    assert rule_kind("Where would you relocate? Tell us about it", "checkbox_group") == "short"
    assert rule_kind("When can you start? Describe", "date_parts") == "short"


def test_type_into_controlled_box(page):
    page.goto(URL)
    filler.type_into(page, "#g-year", "2027")
    assert page.input_value("#g-year") == "2027"


def test_read_values_reads_split_dates_and_skips_groups(page):
    page.goto(URL)
    fields = filler.scan_form(page)
    d, g = by_label(fields, "available to start"), by_label(fields, "relocating")
    filler._set(page, d, "15/05/2027")
    assert filler.read_values(page, [d, g]) == {d.selector: "15/05/2027"}


def test_clear_values_empties_split_dates(page):
    page.goto((FORMS / "workday_questions.html").as_uri())
    d = by_label(filler.scan_form(page), "graduation")
    filler._set(page, d, "May 2027")  # typed: pasting "" would not clear these boxes either
    filler.clear_values(page, [d])
    assert page.evaluate("[document.getElementById('g-month').value, document.getElementById('g-year').value]") == ["", ""]
