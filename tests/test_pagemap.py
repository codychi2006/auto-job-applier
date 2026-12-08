"""Page map: every control a person could use, outlined in reading order for Claude."""
import shutil
from pathlib import Path

import pytest

from app import filler, pagemap
from app.pagemap import MapControl, PageMap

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


def _open(session, name="human.html"):
    session.open_job({"id": 1, "url": (FORMS / name).as_uri(), "apply_url": None, "apply_mode": "auto"})


def test_map_finds_controls_the_scanner_misses(session):
    _open(session)
    pm, _ = session.page_map(1, [])
    kinds = {c.label: c.kind for c in pm.controls.values()}
    assert kinds["Will you need sponsorship?"] == "radio_group"
    assert kinds["Anything else we should know?"] == "editable"
    assert kinds["Open to relocation?"] == "buttons"
    assert kinds["Pronouns"] == "select"
    assert "password" not in {c.kind for c in pm.controls.values()}
    assert "Password" not in kinds
    assert len(pm.controls) == 5  # helper input and the Submit button aren't controls


def test_outline_never_holds_typed_text(session):
    _open(session)
    pm, _ = session.page_map(1, [])
    out = pm.outline()
    assert "SECRETVALUE" not in out and "filled" in out and "Will you need sponsorship?" in out
    assert "Unrelated footer" not in out
    sp = next(c for c in pm.controls.values() if c.kind == "radio_group")
    assert sp.options == ["Yes", "No"] and f"[{sp.id}]" in out


def test_ids_stable_across_calls(session):
    _open(session)
    a, _ = session.page_map(1, [])
    b, _ = session.page_map(1, [])
    assert list(a.controls) == list(b.controls) and a.sig == b.sig


def test_scanned_fields_link_to_controls(session):
    _open(session)
    fields = session.rescan(1)
    pm, links = session.page_map(1, fields)
    name = next(f for f in fields if f.label == "Full name")
    assert pm.controls[links[name.selector]].label == "Full name"


def test_map_fields_fill_through_the_usual_setters(session):
    _open(session)
    pm, _ = session.page_map(1, [])
    by = {c.label: c for c in pm.controls.values()}

    def go(ctx):
        page = session._page(1)
        for label, val in (("Will you need sponsorship?", "No"), ("Open to relocation?", "Yes"),
                           ("Anything else we should know?", "Hello"), ("Pronouns", "they/them")):
            filler._set(page, pagemap.field_for(by[label]), val)
    session.call(go)
    after, _ = session.page_map(1, [])
    st = {c.label: (c.state, c.filled) for c in after.controls.values()}
    assert st["Will you need sponsorship?"] == ("No", True)
    assert st["Open to relocation?"] == ("Yes", True)
    assert st["Anything else we should know?"][1] is True
    assert st["Pronouns"] == ("they/them", True)


def test_outline_cut_marks_map():
    pm = PageMap(lines=["x" * 1000] * 40, controls={}, sig="s", cut=False)
    out = pm.outline()
    assert len(out) <= pagemap.OUTLINE_MAX and pm.cut


def test_outline_shows_notes():
    c = MapControl(id="c1", kind="text", label="Phone", options=[], required=True, state="", filled=False)
    pm = PageMap(lines=["\x00c1"], controls={"c1": c}, sig="s", cut=False)
    assert pm.outline({"c1": "rule: your Profile phone"}) == '[c1] text "Phone" empty [required] rule: your Profile phone'


def test_ids_never_reused_after_rerender(session):
    _open(session, "human2.html")
    a, _ = session.page_map(1, [])
    old = next(c.id for c in a.controls.values() if c.label == "Need sponsorship?")
    session.call(lambda ctx: session._page(1).evaluate(
        "() => { const s = document.getElementById('slot'); s.innerHTML = '<label for=b>If yes, explain</label><input id=b>'; }"))
    b, _ = session.page_map(1, [])
    new = next(c.id for c in b.controls.values() if c.label == "If yes, explain")
    assert new != old and new not in a.controls


def test_combobox_text_never_in_outline(session):
    _open(session, "human2.html")
    pm, _ = session.page_map(1, [])
    assert "Main St" not in pm.outline()
    addr = next(c for c in pm.controls.values() if c.label == "Address")
    assert addr.filled and addr.state == ""


def test_workday_chip_counts_as_filled(session):
    _open(session, "human2.html")
    pm, _ = session.page_map(1, [])
    sk = next(c for c in pm.controls.values() if c.label == "Skills")
    assert sk.filled and sk.state == "Python"


def test_radio_group_presses_the_radio_not_a_nearby_button(session):
    _open(session, "human3.html")
    pm, _ = session.page_map(1, [])
    auth = next(c for c in pm.controls.values() if c.kind == "radio_group")
    session.call(lambda ctx: filler._set(session._page(1), pagemap.field_for(auth), "No"))
    got = session.call(lambda ctx: session._page(1).evaluate(
        "() => [document.querySelector('input[value=no]').checked, [...document.querySelectorAll('[aria-pressed=true]')].length]"))
    assert got == [True, 0]


def test_plain_choice_buttons_are_a_question(session):
    _open(session, "human3.html")
    pm, _ = session.page_map(1, [])
    over = [c for c in pm.controls.values() if c.label == "Are you over 18?"]
    assert len(over) == 1 and over[0].kind == "buttons" and over[0].options == ["Yes", "No"]
    assert not any(c.options == ["Add another", "Remove"] for c in pm.controls.values())
    session.call(lambda ctx: filler._set(session._page(1), pagemap.field_for(over[0]), "No"))
    on = session.call(lambda ctx: session._page(1).evaluate(
        "() => [...document.querySelectorAll('button')].filter(b => b.dataset.on).map(b => b.innerText)"))
    assert on == ["No"]


def test_small_search_form_is_not_mistaken_for_the_application(session):
    _open(session, "human4.html")
    pm, _ = session.page_map(1, [])
    labels = {c.label for c in pm.controls.values()}
    assert "Have you ever worked for us before?" in labels and "First name" in labels


def _raw(lines, controls):
    return {"host": "acme.test", "lines": lines, "controls": controls}


def test_sig_ignores_page_text_but_not_questions():
    q = {"id": "c1", "kind": "text", "label": "Favorite color", "required": True}
    a = pagemap.from_raw(_raw(["Apply for Software Intern", "\x00c1", "resume.pdf"], [q]))
    b = pagemap.from_raw(_raw(["Apply for Data Analyst", "\x00c1", "Uploaded: cv-final.pdf"], [q]))
    assert a.sig == b.sig  # the same questions: the same page, whatever job it is for
    more = {"id": "c2", "kind": "radio_group", "label": "Need sponsorship?", "options": ["Yes", "No"]}
    c = pagemap.from_raw(_raw(["Apply for Data Analyst", "\x00c1", "\x00c2"], [q, more]))
    assert c.sig != b.sig
    d = pagemap.from_raw(_raw(["\x00c1"], [{**q, "required": False}]))
    assert d.sig != a.sig


def test_a_box_carrying_another_boxs_id_gets_its_own(session):
    # OCLC (Workday): "Have you previously worked for OCLC?" shared id c0 with the language button, so the map
    # kept only one of them and Claude never saw the question
    _open(session, "stale_ids.html")
    pm, _ = session.page_map(1, [])
    kinds = {c.label: c.kind for c in pm.controls.values()}
    assert kinds.get("Have you previously worked for OCLC?") == "radio_group"
    assert {"First Name", "Last Name"} <= set(kinds)
    ids = session.call(lambda ctx: session._page(1).evaluate(
        "() => [...document.querySelectorAll('[data-aja-id]')].map(e => e.getAttribute('data-aja-id'))"))
    assert len(ids) == len(set(ids))


def test_pages_read_under_older_instructions_are_read_again(monkeypatch):
    # ECM Tek was marked read when Claude still hid optional questions: a new read version makes it new again
    raw = {"host": "acme.test", "lines": ["\x00c1"], "controls": [{"id": "c1", "kind": "text", "label": "Desired Pay"}]}
    before = pagemap.from_raw(raw).sig
    monkeypatch.setattr(pagemap, "READ_VERSION", pagemap.READ_VERSION + 1)
    assert pagemap.from_raw(raw).sig != before
