from pathlib import Path

from tests.conftest import make_job

FIX = Path(__file__).parent / "fixtures" / "onsite"
LI_URL = "https://www.linkedin.com/jobs/view/123/?trk=abc"
HS_URL = "https://app.joinhandshake.com/stu/jobs/9876"


def _html(name):
    return (FIX / name).read_text()


def test_site_for():
    from app import onsite
    assert onsite.site_for("https://www.linkedin.com/jobs/view/123") == "linkedin"
    assert onsite.site_for("https://app.joinhandshake.com/jobs/9") == "handshake"
    assert onsite.site_for("https://boards.greenhouse.io/x") is None
    assert onsite.site_for("") is None


def test_external_id():
    from app import onsite
    assert onsite.external_id_for("linkedin", LI_URL) == "123"
    assert onsite.external_id_for("linkedin", "https://www.linkedin.com/jobs/search/?currentJobId=456&k=x") == "456"
    assert onsite.external_id_for("handshake", HS_URL) == "9876"


def test_extract_linkedin_without_jsonld():
    from app import onsite
    job = onsite.extract_job(LI_URL, _html("linkedin_job.html"))
    assert job["title"] == "Software Engineer Intern"
    assert job["company"] == "Acme"
    assert job["location"] == "New York, NY"
    assert "Python" in job["description"]
    assert job["source"] == "linkedin" and job["external_id"] == "123"
    assert job["apply_mode"] == "manual"


def test_extract_jsonld():
    from app import onsite
    job = onsite.extract_job(HS_URL, _html("handshake_job.html"))
    assert (job["title"], job["company"], job["location"]) == ("Data Science Intern", "Globex", "Boston, MA")
    assert job["source"] == "handshake" and job["external_id"] == "9876"


def test_extract_blank_returns_none():
    from app import onsite
    assert onsite.extract_job(LI_URL, _html("blank.html")) is None
    assert onsite.extract_job("https://example.com/x", _html("linkedin_job.html")) is None


def test_add_new_then_seen_again_counts_once(tmp_db):
    from app import onsite
    r = onsite.add_job_from_page(LI_URL, _html("linkedin_job.html"))
    assert r.created and not r.already_known and r.job_id
    r2 = onsite.add_job_from_page(LI_URL, _html("linkedin_job.html"))
    assert not r2.created and r2.job_id == r.job_id
    assert onsite.seen_counts()["linkedin"] == {"added": 1, "known": 0}


def test_add_known_from_greenhouse(tmp_db):
    from app import onsite
    from app.sources.base import make_job as mk
    tmp_db.upsert_job(mk(**make_job(title="Software Engineer Intern", location="New York, NY")))
    r = onsite.add_job_from_page(LI_URL, _html("linkedin_job.html"))
    assert r.already_known and not r.created and r.known_source == "greenhouse:acme"
    assert onsite.seen_counts()["linkedin"] == {"added": 0, "known": 1}


def test_known_only_from_other_onsite_site_is_not_known(tmp_db):
    from app import onsite
    html = _html("linkedin_job.html")
    onsite.add_job_from_page("https://app.joinhandshake.com/stu/jobs/55", html)
    r = onsite.add_job_from_page(LI_URL, html)
    assert not r.already_known and not r.created
    assert onsite.seen_counts()["linkedin"] == {"added": 1, "known": 0}


def test_unreadable_page_returns_none(tmp_db):
    from app import onsite
    assert onsite.add_job_from_page(LI_URL, _html("blank.html")) is None
    assert onsite.seen_counts() == {}


# ---- one form step ----
from app import filler
from app.answers import Lookup

F = filler.Field


def _plan(fields, lookups, profile=None):
    return filler.plan_fill(fields, profile or {"email": "other@x.com", "first_name": "Jordan"},
                            lambda label, ft: lookups.get(label, Lookup(None, "short", None, False)))


def test_step_values_skips_fields_with_user_text():
    from app import onsite
    plan = _plan([F("#email", "Email", "email"), F("#fn", "First name", "text")], {})
    vals = onsite.step_values(plan, {"#email": "me@x.com", "#fn": ""}, None)
    assert vals == {"#fn": "Jordan"}


def test_step_values_fills_choice_from_saved_answer():
    from app import onsite
    plan = _plan([F("#sel", "Authorized?", "select", options=["Yes", "No"])],
                 {"Authorized?": Lookup(5, "short", "Yes", False)})
    assert onsite.step_values(plan, {"#sel": ""}, None) == {"#sel": "Yes"}


def test_second_fill_keeps_user_edit():
    from app import onsite
    plan = _plan([F("#q", "Pronouns", "text")], {"Pronouns": Lookup(3, "short", "old", False)})
    prev = onsite.StepState(1, plan, {"#q": "old"})
    assert onsite.step_values(plan, {"#q": "edited"}, prev) == {}
    assert onsite.step_values(plan, {"#q": "old"}, prev) == {"#q": "old"}


def test_unlabelled_field_is_not_filled_from_memory():
    from app import onsite
    plan = _plan([F("input[name=\"x1\"]", "x1", "text", labelled=False)], {"x1": Lookup(3, "short", "zzz", True)})
    assert onsite.step_values(plan, {}, None) == {}


def test_highlight_selectors():
    from app import onsite
    fields = [F("#fn", "First name", "text"), F("#a", "Auth?", "select", options=["Yes"]),
              F("#w", "Why us?", "textarea"), F("#auto", "Sponsorship?", "text"), F("#cv", "Resume", "file")]
    plan = _plan(fields, {"Auth?": Lookup(5, "short", "Yes", False), "Sponsorship?": Lookup(6, "short", "No", True)})
    assert set(onsite.highlight_selectors(plan)) == {"#a", "#w", "#cv"}


def test_safe_lookup_falls_back(tmp_db):
    from app import onsite

    def boom(label, ft):
        raise RuntimeError("no key")
    lk = onsite.safe_lookup(boom)("Why us?", "textarea")
    assert isinstance(lk, Lookup) and lk.answer is None


def test_scan_scoped_to_dialog():
    import shutil
    from playwright.sync_api import sync_playwright
    exe = shutil.which("google-chrome") or shutil.which("chromium")
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, executable_path=exe) if exe else p.chromium.launch(headless=True)
        page = b.new_page()
        page.goto((FIX / "easy_apply_step.html").as_uri())
        root = page.evaluate(filler.ROOT_JS)
        labels = [f.label for f in filler.scan_form(page, root)]
        assert "Search jobs" not in labels and "First name" in labels and len(labels) == 5
        assert "Search jobs" in [f.label for f in filler.scan_form(page)]
        b.close()
