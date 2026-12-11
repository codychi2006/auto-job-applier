"""trace6: Genius Sports and Smartsheet dropdowns, Proofpoint's Workday dates, Smartsheet's "End date year"."""
import json
import shutil
from pathlib import Path

import pytest

from app import answers, fieldfix, filler

FORMS = Path(__file__).parent / "fixtures" / "forms"
EXE = shutil.which("google-chrome") or shutil.which("chromium")


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr(filler, "account_email", lambda: "")
    fieldfix.set_fixer(None)

    def launch(p, profile_dir):
        kw = {"executable_path": EXE} if EXE else {}
        return p.chromium.launch_persistent_context(str(tmp_path / "prof"), headless=True, **kw)
    s = filler.BrowserSession(launcher=launch)
    yield s
    s.close()
    s._thread.join(timeout=15)


def _open(session):
    job = {"id": 1, "url": (FORMS / "covered_boxes.html").as_uri(), "apply_url": None, "apply_mode": "auto"}
    return session.open_job(job)


def _eval(session, js):
    return session.call(lambda ctx: session._pages[1].evaluate(js))


def _log(tmp_path):
    p = tmp_path / "data" / "trace.log"
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def test_a_year_box_holding_the_year_of_a_date_answer_took_it():
    assert fieldfix.stuck("number", "December 2027", "2027") is True
    assert fieldfix.stuck("number", "December 2027", "2026") is False


def test_number_year_box_gets_the_year_of_a_month_year_answer(session):
    fields = {f.label: f for f in _open(session)}
    ey = fields["End date year"]
    assert ey.field_type == "number"
    plan = filler.plan_fill([ey], {}, lambda l, t: answers.Lookup(None, "short", None, False))
    problems = session.fill_job(1, plan, {ey.selector: "December 2027"}, None)
    assert problems == []
    assert _eval(session, "() => document.getElementById('ey').value") == "2027"


def test_dropdown_under_a_cover_still_opens_and_picks(session):
    fields = {f.label: f for f in _open(session)}
    src = fields["How did you hear about us?"]
    assert src.field_type == "combobox"
    assert src.options == ["LinkedIn", "Job Board", "Other"]  # read even though a click on the box lands on the cover
    plan = filler.plan_fill([src], {}, lambda l, t: answers.Lookup(None, "short", None, False))
    problems = session.fill_job(1, plan, {src.selector: "Other"}, None)
    assert problems == []
    assert _eval(session, "() => document.getElementById('src-picked').textContent") == "Other"


def test_blocked_click_is_logged_with_what_was_in_the_way(session, tmp_path):
    _open(session)
    session.call(lambda ctx: filler._press(session._pages[1], "#src", open_list=True))
    blocked = [e for e in _log(tmp_path) if e.get("event") == "click.blocked"]
    assert blocked and blocked[0]["selector"] == "#src"
    assert "intercepts pointer events" in blocked[0]["why"]


def test_workday_date_sections_under_their_display_boxes_are_typed(session):
    fields = [f for f in _open(session) if f.field_type == "date_parts"]
    assert len(fields) == 1 and fields[0].parts == "MY"
    plan = filler.plan_fill(fields, {}, lambda l, t: answers.Lookup(None, "short", None, False))
    problems = session.fill_job(1, plan, {fields[0].selector: "08/2024"}, None)
    assert problems == []
    assert _eval(session, "() => [sm.value, sy.value]") == ["08", "2024"]
