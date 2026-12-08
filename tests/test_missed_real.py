"""Questions missed on real sites (ECM Tek on BambooHR, OCLC on Workday)."""
import shutil
from pathlib import Path

import pytest

from app import fieldfix, filler
from app.filler import Field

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
    session.open_job({"id": 1, "url": (FORMS / "human5.html").as_uri(), "apply_url": None, "apply_mode": "auto"})


def test_dash_select_dropdown_is_empty_not_answered(session):
    _open(session)
    fields = session.rescan(1)
    state = next(f for f in fields if f.label.startswith("State"))
    assert state.value == ""
    pm, _ = session.page_map(1, fields)
    st = next(c for c in pm.controls.values() if c.label.startswith("State"))
    assert not st.filled and st.state == ""


def test_radio_reads_its_label_for_text(session):
    _open(session)
    fields = session.rescan(1)
    prev = next(f for f in fields if f.field_type == "radio")
    session.call(lambda ctx: filler._set(session._page(1), prev, "No"))
    got = session.call(lambda ctx: filler.read_current(session._page(1), [prev]))
    assert got[prev.selector] == "No"


def test_radio_is_checked_after_filling():  # stuck() answers "did the field take it?"
    assert fieldfix.stuck("radio", "No", "") is False
    assert fieldfix.stuck("radio", "No", "No") is True


def test_lone_file_box_without_a_resume_label_gets_the_resume():
    f = Field("input >> nth=8", "file-input", "file", required=True)
    plan = filler.plan_fill([f], {}, lambda label, ftype: None)
    assert plan.resume_selector == "input >> nth=8"


def test_cover_letter_box_is_never_the_resume():
    f = Field("#c", "Cover letter", "file")
    plan = filler.plan_fill([f], {}, lambda label, ftype: None)
    assert plan.resume_selector is None and plan.cover_selector == "#c"


def test_boxes_with_counter_ids_are_found_after_the_site_redraws_them(session):
    session.open_job({"id": 1, "url": (FORMS / "remount.html").as_uri(), "apply_url": None, "apply_mode": "auto"})
    fields = session.rescan(1)
    addr = next(f for f in fields if f.label == "Address")
    first = next(f for f in fields if f.label == "First Name")
    assert first.selector == "#firstName"  # a plain id is kept
    session.call(lambda ctx: session._page(1).evaluate("() => window.redraw()"))
    page = lambda: session._page(1)
    session.call(lambda ctx: filler._set(page(), addr, "134 Main St"))
    got = session.call(lambda ctx: filler.read_current(page(), [addr]))
    assert got[addr.selector] == "134 Main St"


def test_a_failed_pick_says_why_and_saves_the_page(session, tmp_path, monkeypatch):
    monkeypatch.setattr(filler, "data_dir", lambda: tmp_path)
    session.open_job({"id": 1, "url": (FORMS / "remount.html").as_uri(), "apply_url": None, "apply_mode": "auto"})
    gone = Field("#no-such-box", "Degree", "combobox")
    plan = filler.FillPlan(known={gone.selector: "Bachelor's"}, known_fields=[gone])
    problems = session.call(lambda ctx: filler.fill(session._page(1), plan, {}))
    assert len(problems) == 1 and "Degree" in problems[0]
    assert "TimeoutError" in problems[0] and "saved to" in problems[0]
    assert list((tmp_path / "debug").glob("dropdown-degree-*.html"))


def test_menu_left_open_by_reading_its_choices_still_takes_a_pick(session):
    # ECM Tek: reading State's choices left its menu open (Escape doesn't close it), so the pick's click on the
    # button closed it again and no choice was found
    session.open_job({"id": 1, "url": (FORMS / "toggle_menu.html").as_uri(), "apply_url": None, "apply_mode": "auto"})
    state = Field("#st", "State", "listbox")
    page = lambda: session._page(1)
    names = session.call(lambda ctx: filler._read_choices(page(), state))
    assert "New York" in names
    session.call(lambda ctx: filler._set(page(), state, "New York"))
    assert session.call(lambda ctx: page().inner_text("#st")) == "New York"


def test_bamboohr_dropdown_is_named_by_its_label_not_its_current_text(session):
    # ECM Tek: State was read as "State –Select–" and optional, so the Profile's state never answered it and the
    # app finished the page with it empty
    session.open_job({"id": 1, "url": (FORMS / "toggle_menu.html").as_uri(), "apply_url": None, "apply_mode": "auto"})
    fields = session.rescan(1)
    state = next(f for f in fields if f.field_type == "listbox")
    assert state.label == "State" and state.required
    pm, _ = session.page_map(1, fields)
    st = next(c for c in pm.controls.values() if c.kind == "listbox")
    assert st.label == "State" and st.required
    plan = filler.plan_fill(fields, {"location": "Syosset, NY"}, lambda label, ftype: None)
    assert plan.known.get(state.selector) == "New York"


def _state_plan():
    st = Field("#st", "State", "listbox", required=True)
    return st, filler.FillPlan(known={"#st": "New York"}, known_fields=[st])


def test_a_pick_the_site_lost_is_tried_again(session):
    # ECM Tek: the app picked New York, reported nothing, and State was empty on the page
    session.open_job({"id": 1, "url": (FORMS / "toggle_menu.html").as_uri(), "apply_url": None, "apply_mode": "auto"})
    page = lambda: session._page(1)
    session.call(lambda ctx: page().evaluate("() => { window.DROP_FIRST = true; }"))
    st, plan = _state_plan()
    problems = session.call(lambda ctx: filler.fill(page(), plan, {}))
    assert problems == [] and session.call(lambda ctx: page().inner_text("#st")) == "New York"


def test_a_pick_that_never_sticks_is_flagged(session, monkeypatch):
    session.open_job({"id": 1, "url": (FORMS / "toggle_menu.html").as_uri(), "apply_url": None, "apply_mode": "auto"})
    page = lambda: session._page(1)
    session.call(lambda ctx: page().evaluate(
        "() => { document.getElementById('fab-menu48').addEventListener('click', e => e.stopImmediatePropagation(), true); }"))
    st, plan = _state_plan()
    problems = session.call(lambda ctx: filler.fill(page(), plan, {}))
    assert len(problems) == 1 and "State" in problems[0] and "didn't keep" in problems[0]
