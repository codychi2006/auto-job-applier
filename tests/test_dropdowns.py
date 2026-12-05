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
