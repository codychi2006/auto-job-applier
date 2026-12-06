"""Ashby-style forms (Nooks): question titles as plain labels, required drawn by CSS, Yes/No button pairs."""
import shutil
from pathlib import Path

import pytest

from app import filler

FORMS = Path(__file__).parent / "fixtures" / "forms"
EXE = shutil.which("google-chrome") or shutil.which("chromium")
HYBRID = "Are you able to come in to the San Francisco office, at least, on a hybrid basis?"
TEXT_ME = "It's ok to text me updates on my application."


@pytest.fixture
def session(tmp_path, monkeypatch, tmp_db):
    monkeypatch.setattr(filler, "account_email", lambda: "")

    def launch(p, profile_dir):
        kw = {"executable_path": EXE} if EXE else {}
        return p.chromium.launch_persistent_context(str(tmp_path / "prof"), headless=True, **kw)
    s = filler.BrowserSession(launcher=launch)
    yield s
    s.close()
    s._thread.join(timeout=15)


@pytest.fixture
def fields(session):
    got = session.open_job({"id": 1, "url": (FORMS / "ashby_form.html").as_uri(), "apply_url": None,
                            "apply_mode": "auto"})
    session.found = got
    return {f.label: f for f in got}


def test_radio_groups_use_the_question_title(fields):
    assert fields[HYBRID].field_type == "radio" and fields[HYBRID].options == ["Yes, I live locally", "No"]
    assert "What gender do you identify with?" in fields
    assert not any(label.startswith("g_") for label in fields)


def test_required_drawn_by_css_counts(fields):
    assert fields[HYBRID].required and fields["Location"].required and fields[TEXT_ME].required
    assert not fields["What gender do you identify with?"].required
    assert not fields["LinkedIn Profile URL"].required and fields["Full Name"].required


def test_combobox_takes_its_field_title_not_the_hint(fields):
    assert fields["Location"].field_type == "combobox" and "Start typing..." not in fields


def test_yes_no_buttons_are_one_question_and_fill(session, fields):
    f = fields[TEXT_ME]
    assert (f.field_type, f.options) == ("buttons", ["Yes", "No"])
    plan = filler.plan_fill(list(fields.values()), {}, lambda label, ftype: None)
    session.fill_job(1, plan, {f.selector: "Yes"}, None)
    page = session._pages[1]
    pressed = session.call(lambda ctx: page.evaluate(
        "[...document.querySelectorAll('[aria-pressed=true]')].map(b => b.innerText)"))
    assert pressed == ["Yes"]


def test_yes_no_hidden_checkbox_is_not_a_second_question(session, fields):
    car = [f for f in session.found if f.label == "Do you have a car?" or f.selector == 'input[name="c622"]']
    assert [(f.field_type, f.required) for f in car] == [("buttons", False)]
