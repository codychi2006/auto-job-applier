"""Custom dropdowns (Workday "Select One" buttons) and nested ones (Job Board > LinkedIn)."""
import shutil
from pathlib import Path

import pytest

from app import answers, filler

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
    job = {"id": 1, "url": (FORMS / "dropdowns.html").as_uri(), "apply_url": None, "apply_mode": "auto"}
    return {f.label: f for f in session.open_job(job)}


def test_reads_custom_and_nested_dropdowns(session):
    f = _open(session)
    assert f["Degree"].field_type == "listbox" and f["Degree"].required
    assert f["Degree"].options == ["Bachelor's Degree", "Master's Degree", "PhD"]
    assert f["How Did You Hear About Us?"].options == [
        "Company Website", "Job Board > LinkedIn", "Job Board > Indeed", "Job Board > Handshake",
        "Referral > Employee", "Referral > Professor"]
    assert not f["Pronouns"].required
    text = session.call(lambda ctx: session._pages[1].evaluate("() => document.getElementById('deg').innerText"))
    assert text == "Select One"  # reading the choices picked nothing


def test_fills_custom_and_nested_dropdowns(session):
    f = _open(session)
    plan = filler.plan_fill(list(f.values()), {}, lambda l, t: answers.Lookup(None, "short", None, False))
    assert f["School"].field_type == "combobox" and f["School"].options == []
    values = {f["School"].selector: "Stony Brook", f["Degree"].selector: "Bachelor's Degree", f["How Did You Hear About Us?"].selector: "Job Board > LinkedIn"}
    session.fill_job(1, plan, values, None)
    got = session.call(lambda ctx: session._pages[1].evaluate(
        "() => [document.getElementById('deg').innerText, document.getElementById('src').innerText]"))
    assert got == ["Bachelor's Degree", "Job Board / LinkedIn"]
    assert session.call(lambda ctx: session._pages[1].evaluate("() => window.SCHOOL")) == "Stony Brook University"


def test_dropdowns_are_choice_questions():
    assert answers.rule_kind("Degree", "listbox") == "short"
    assert "listbox" in filler.CHOICE_TYPES and "combobox" in filler.CHOICE_TYPES


def test_known_dropdowns_answer_themselves_from_profile():
    F = filler.Field
    profile = {"location": "Stony Brook, NY", "school": "Stony Brook University", "degree": "B.S.",
               "phone": "555-0100"}
    fields = [F("#s", "State", "listbox", options=["New Jersey", "New York", "Ohio"]),
              F("#c", "Country", "select", options=["Australia", "United States of America"]),
              F("#d", "Degree", "listbox", options=["Bachelor's Degree", "Master's Degree"]),
              F("#ci", "City", "text"),
              F("#sc", "School", "combobox"),
              F("#cc", "Country Phone Code", "listbox", options=["Australia (+61)", "United States of America (+1)"]),
              F("#x", "Phone Device Type", "listbox", options=["Mobile", "Landline"])]
    plan = filler.plan_fill(fields, profile, lambda l, t: answers.Lookup(None, "short", None, False))
    assert plan.known == {"#s": "New York", "#c": "United States of America", "#d": "Bachelor's Degree",
                          "#ci": "Stony Brook", "#sc": "Stony Brook University",
                          "#cc": "United States of America (+1)"}
    assert [q.field.label for q in plan.questions] == ["Phone Device Type"]


def test_us_does_not_match_australia():
    assert filler._best_option(["Australia", "USA"], "US") == 1


def test_long_lists_and_workday_search_prompts(session):
    f = _open(session)
    assert f["State"].options[-1] == "New York" and len(f["State"].options) == 61
    assert f["Referral Source"].field_type == "combobox"
    assert f["Referral Source"].options == ["Career Fair", "Social Media > Instagram", "Social Media > TikTok"]
    plan = filler.plan_fill(list(f.values()), {}, lambda l, t: answers.Lookup(None, "short", None, False))
    problems = session.fill_job(1, plan, {f["State"].selector: "New York",
                                          f["Referral Source"].selector: "Social Media > TikTok"}, None)
    assert problems == []
    got = session.call(lambda ctx: session._pages[1].evaluate(
        "() => [document.getElementById('st').innerText, document.getElementById('picked').innerText]"))
    assert got == ["New York", "Social Media / TikTok"]


def test_unpickable_choice_is_reported_and_page_saved(session, tmp_path, monkeypatch):
    monkeypatch.setenv("JOBAPP_DATA_DIR", str(tmp_path / "data"))
    f = _open(session)
    plan = filler.plan_fill(list(f.values()), {}, lambda l, t: answers.Lookup(None, "short", None, False))
    problems = session.fill_job(1, plan, {f["Degree"].selector: "Associate of Arts"}, None)
    assert len(problems) == 1 and "Associate of Arts" in problems[0] and "Degree" in problems[0]
    assert list((tmp_path / "data" / "debug").glob("dropdown-degree-*.html"))


def test_saved_answer_fits_the_forms_choices():
    F, L, Q = filler.Field, answers.Lookup, filler.PlanQuestion
    hear = Q(F("#h", "How did you hear about us?", "listbox",
               options=["Company Website", "Job Board > LinkedIn", "Job Board > Indeed"]), L(1, "short", "LinkedIn", True))
    auth = Q(F("#a", "Authorized to work?", "radio", options=["Yes, I am authorized", "No"]), L(2, "short", "Yes", False))
    spon = Q(F("#s", "Sponsorship", "select", options=["I will not require sponsorship", "I will require sponsorship"]),
             L(3, "short", "No", True))
    text = Q(F("#t", "Nickname", "text"), L(4, "short", "CC", True))
    for q in (hear, auth, spon, text):
        filler.fit_lookup(q)
    assert (hear.lookup.answer, hear.lookup.auto) == ("Job Board > LinkedIn", True)
    assert auth.lookup.answer == "Yes, I am authorized"
    assert (spon.lookup.answer, spon.lookup.auto) == (None, False)  # no fit: C picks from the form's choices
    assert text.lookup.answer == "CC"


def test_saved_category_with_several_choices_asks_c():
    F, L, Q = filler.Field, answers.Lookup, filler.PlanQuestion
    many = Q(F("#h", "Source", "listbox", options=["Website > Company Website", "Website > Glassdoor", "Referral"]),
             L(1, "short", "website", True))
    one = Q(F("#o", "Source", "listbox", options=["Website > Company Website", "Referral > Employee"]),
            L(2, "short", "Website", True))
    filler.fit_lookup(many)
    filler.fit_lookup(one)
    assert (many.lookup.answer, many.lookup.auto) == (None, False)
    assert one.lookup.answer == "Website > Company Website"


def test_page_drawn_in_pieces_and_hidden_radios(session):
    job = {"id": 1, "url": (FORMS / "progressive.html").as_uri(), "apply_url": None, "apply_mode": "auto"}
    labels = {f.label: f for f in session.open_job(job)}
    assert {"Given Name(s)", "Previously employed here?", "Phone Number", "Phone Extension"} <= set(labels)
    assert labels["Previously employed here?"].options == ["Yes", "No"]
    assert labels["Phone Number"].required and not labels["Phone Extension"].required
    plan = filler.plan_fill(list(labels.values()), {"phone": "555-0100"}, lambda l, t: answers.Lookup(None, "short", None, False))
    assert plan.known.get("#ph") == "555-0100"
    session.fill_job(1, plan, {**plan.known, labels["Previously employed here?"].selector: "No"}, None)
    got = session.call(lambda ctx: session._pages[1].evaluate(
        "() => [document.getElementById('pn').checked, document.getElementById('ph').value]"))
    assert got == [True, "555-0100"]


def _open_phone(session):
    job = {"id": 2, "url": (FORMS / "phone_saved.html").as_uri(), "apply_url": None, "apply_mode": "auto"}
    return {f.label: f for f in session.open_job(job)}


def test_saved_phone_code_chip_not_read_as_a_choice(session):
    fields = _open_phone(session)
    assert fields["Phone Device Type"].options == ["Mobile", "Home"]


def test_saved_phone_code_left_alone(session):
    fields = _open_phone(session)
    assert "Country Phone Code" not in fields  # already answered on the site: never retyped


def test_reads_every_country_in_a_long_lazy_list(session):
    job = {"id": 3, "url": (FORMS / "country_long.html").as_uri(), "apply_url": None, "apply_mode": "auto"}
    opts = {f.label: f for f in session.open_job(job)}["Country"].options
    assert len(opts) == 247 and opts[-2:] == ["United States of America", "Zimbabwe"]


def test_picks_a_country_past_the_first_batch(session):
    job = {"id": 3, "url": (FORMS / "country_long.html").as_uri(), "apply_url": None, "apply_mode": "auto"}
    session.open_job(job)
    page = lambda: session._pages[3]
    session.call(lambda ctx: filler._choose(page(), filler.Field("#ct", "Country", "listbox"), "Zimbabwe"))
    assert session.call(lambda ctx: page().inner_text("#ct")) == "Zimbabwe"


def test_reads_every_country_when_the_list_keeps_all_rows(session):
    # Workday's real Country list keeps every loaded row in the page; reading used to stop at the first 200.
    job = {"id": 5, "url": (FORMS / "country_full.html").as_uri(), "apply_url": None, "apply_mode": "auto"}
    opts = {f.label: f for f in session.open_job(job)}["Country"].options
    assert len(opts) == 247 and opts[-2:] == ["United States of America", "Zimbabwe"]


def test_picks_a_country_past_200_when_the_list_keeps_all_rows(session):
    job = {"id": 5, "url": (FORMS / "country_full.html").as_uri(), "apply_url": None, "apply_mode": "auto"}
    session.open_job(job)
    page = lambda: session._pages[5]
    session.call(lambda ctx: filler._choose(page(), filler.Field("#ct", "Country", "listbox"), "United States of America",
                                            use_ai=False))
    assert session.call(lambda ctx: page().inner_text("#ct")) == "United States of America"


def test_fields_already_answered_on_the_site_are_skipped(session):
    job = {"id": 4, "url": (FORMS / "prefilled.html").as_uri(), "apply_url": None, "apply_mode": "auto"}
    fields = session.open_job(job)
    filled = {f.label for f in fields if f.value}
    assert filled == {"First Name", "Country", "Phone Device Type", "Are you authorized to work in the US?", "Why us?"}
    plan = filler.plan_fill(fields, {"first_name": "Someone", "last_name": "Chi"}, lambda label, ft: None)
    asked = {q.field.label for q in plan.questions} | {f.label for f in plan.known_fields}
    assert asked == {"Last Name", "State", "How Did You Hear About Us?", "Will you need sponsorship?"}
    assert {f.label for f in plan.already} == filled


def test_workday_prompt_searches_on_enter_then_picks(session):
    job = {"id": 5, "url": (FORMS / "prompt_enter.html").as_uri(), "apply_url": None, "apply_mode": "auto"}
    session.open_job(job)
    pg = lambda: session._pages[5]
    session.call(lambda ctx: filler._choose(pg(), filler.Field("#fs", "Field of Study", "combobox"), "Computer Science"))
    assert session.call(lambda ctx: pg().inner_text("#chips")) == "Computer Science"


def test_huge_search_list_not_read_through(session):
    # Greenhouse's School box has thousands of schools: reading them all took minutes before anything was typed.
    # A search box whose list is that long is left as a search box (typing finds the school when filling).
    import time
    job = {"id": 6, "url": (FORMS / "school_long.html").as_uri(), "apply_url": None, "apply_mode": "auto"}
    t = time.time()
    school = {f.label: f for f in session.open_job(job)}["School"]
    assert time.time() - t < 20 and school.field_type == "combobox" and school.options == []
    page = lambda: session._pages[6]
    session.call(lambda ctx: filler._choose(page(), school, "Stony Brook University"))
    assert session.call(lambda ctx: page().input_value("#sc")) == "Stony Brook University"


def test_list_that_keeps_its_rows_is_read_from_the_page_not_screen_by_screen(session):
    # Every loaded row is already in the page's HTML: read them all at once and jump to the end for the next batch,
    # instead of scrolling one screen at a time (that took about 18 s for 247 countries).
    import time
    job = {"id": 7, "url": (FORMS / "country_full.html").as_uri(), "apply_url": None, "apply_mode": "auto"}
    session.open_job(job)
    page = lambda: session._pages[7]
    t = time.time()
    opts = session.call(lambda ctx: filler._read_choices(page(), filler.Field("#ct", "Country", "listbox")))
    assert len(opts) == 247 and opts[-2:] == ["United States of America", "Zimbabwe"]
    assert time.time() - t < 10


def test_long_list_read_once_then_remembered(session, tmp_db):
    # Workday's Country and phone-code lists are the same on every page and site: read them once, then reuse.
    import time
    job = {"id": 8, "url": (FORMS / "country_long.html").as_uri(), "apply_url": None, "apply_mode": "auto"}
    session.open_job(job)
    page = lambda: session._pages[8]
    f = filler.Field("#ct", "Country", "listbox")
    first = session.call(lambda ctx: filler._read_choices(page(), f))
    t = time.time()
    again = session.call(lambda ctx: filler._read_choices(page(), f))
    assert again == first and len(again) == 247
    assert time.time() - t < 3


def test_nested_choices_that_load_late_are_waited_for(session):
    # OCLC: "OCLC Career Websites" opened, its "Corporate Website" showed a moment later, after the app had looked
    f = _open(session)
    page = lambda: session._pages[1]
    session.call(lambda ctx: page().evaluate("() => { window.SLOW = true; }"))
    session.call(lambda ctx: filler._set(page(), f["How Did You Hear About Us?"], "Job Board > Indeed"))
    assert session.call(lambda ctx: page().evaluate("() => document.getElementById('src').innerText")) == "Job Board / Indeed"
