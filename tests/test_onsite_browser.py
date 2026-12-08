"""The in-page toolbar, driven the way C would: the test clicks the buttons and Next itself."""
import shutil
import time
from pathlib import Path

import pytest

from app import filler, onsite
from app.answers import Lookup

FIX = Path(__file__).parent / "fixtures" / "onsite"
EXE = shutil.which("google-chrome") or shutil.which("chromium")
URL = (FIX / "easy_apply_step.html").as_uri()


def wait(cond, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(0.1)
    raise AssertionError("timed out")


@pytest.fixture
def s(tmp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(onsite, "site_for", lambda url: "linkedin" if url.startswith(("file:", "https://www.linkedin")) else None)
    tmp_db.save_profile({"first_name": "Jordan", "phone": "555-0100"})
    with tmp_db.db() as c:
        c.execute("INSERT INTO questions(norm_text, text, kind, answer, confirm_streak, auto, updated_at) "
                  "VALUES('x','Are you legally authorized to work in the United States?','short','Yes',0,0,'t')")
    qid = 1

    def lookup(label, ftype):
        if "authorized" in label:
            return Lookup(qid, "short", "Yes", False)
        return Lookup(None, "writing" if ftype == "textarea" else "short", None, False)

    def launch(p, profile_dir):
        kw = {"executable_path": EXE} if EXE else {}
        return p.chromium.launch_persistent_context(str(tmp_path / "prof"), headless=True, **kw)
    holder = {}
    sess = filler.BrowserSession(launcher=launch, hosts=None,
                                 assistant=onsite.OnsiteAssistant(lambda: holder["s"], lookup=lookup, reader=None))
    holder["s"] = sess
    sess.open_site(URL)
    yield sess
    sess.close()
    sess._thread.join(timeout=15)


def page_of(s):
    return s.call(lambda ctx: next(p for p in ctx.pages if p.url == URL))


def ev(s, js, arg=None):
    pg = page_of(s)
    return s.call(lambda ctx: pg.evaluate(js, arg))


def click(s, sel):
    pg = page_of(s)
    s.call(lambda ctx: pg.click(sel))


def test_toolbar_fill_fills_dialog(s):
    click(s, "#aja-fill")
    wait(lambda: "Filled" in (ev(s, "() => document.getElementById('aja-msg').textContent") or ""))
    assert ev(s, "() => document.getElementById('fn').value") == "Jordan"
    assert ev(s, "() => document.getElementById('ph').value") == "555-9999"  # LinkedIn's prefill kept
    assert ev(s, "() => document.getElementById('auth').value") == "Yes"
    assert "255, 204, 0" in ev(s, "() => getComputedStyle(document.getElementById('why')).outlineColor")
    assert ev(s, "() => document.getElementById('cv').files.length") == 0
    assert ev(s, "() => document.getElementById('search').value") == ""


def test_next_records_answers(s, tmp_db):
    click(s, "#aja-fill")
    wait(lambda: "Filled" in (ev(s, "() => document.getElementById('aja-msg').textContent") or ""))
    pg = page_of(s)
    s.call(lambda ctx: pg.fill("#why", "Because"))
    click(s, "#next")

    def log():
        with tmp_db.db() as c:
            return c.execute("SELECT q.text, l.action FROM question_log l JOIN questions q ON q.id=l.question_id "
                             "ORDER BY l.id").fetchall()
    rows = wait(lambda: len(log()) >= 3 and log())
    got = {r["text"]: r["action"] for r in rows}
    assert got["Are you legally authorized to work in the United States?"] == "confirmed"
    assert got["Why do you want to work at Acme?"] == "new"
    assert got["Willing to relocate?"] == "new"  # the radio's choice as C submitted it
    time.sleep(0.5)
    assert len(log()) == 3


def test_fill_twice_keeps_typed_text(s):
    click(s, "#aja-fill")
    wait(lambda: "Filled" in (ev(s, "() => document.getElementById('aja-msg').textContent") or ""))
    pg = page_of(s)
    s.call(lambda ctx: pg.fill("#fn", "Jo"))
    ev(s, "() => { document.getElementById('aja-msg').textContent = ''; }")
    click(s, "#aja-fill")
    wait(lambda: "Filled" in (ev(s, "() => document.getElementById('aja-msg').textContent") or ""))
    assert ev(s, "() => document.getElementById('fn').value") == "Jo"


def test_add_button_counts(s):
    click(s, "#aja-add")
    msg = wait(lambda: (ev(s, "() => document.getElementById('aja-msg').textContent") or "").startswith("Added") and
               ev(s, "() => document.getElementById('aja-msg').textContent"))
    assert "Software Engineer Intern" in msg
    assert onsite.seen_counts() == {"linkedin": {"added": 1, "known": 0}}


def test_relaunch_reinstalls_toolbar(s):
    s.call(lambda ctx: ctx.close())
    s.open_site(URL)
    assert ev(s, "() => !!document.getElementById('aja-fill')")


def test_rejected_next_then_fixed_records_answer(s, tmp_db):
    click(s, "#aja-fill")
    wait(lambda: "Filled" in (ev(s, "() => document.getElementById('aja-msg').textContent") or ""))
    click(s, "#next")  # Why? is empty: the site refuses
    wait(lambda: ev(s, "() => document.getElementById('err').textContent"))
    pg = page_of(s)
    s.call(lambda ctx: pg.fill("#why", "Because"))
    click(s, "#next")

    def log():
        with tmp_db.db() as c:
            return [(r["text"], r["action"]) for r in c.execute(
                "SELECT q.text, l.action FROM question_log l JOIN questions q ON q.id=l.question_id ORDER BY l.id")]
    wait(lambda: ("Why do you want to work at Acme?", "new") in log())
    assert sum(1 for t, a in log() if a == "confirmed") == 1


def test_fill_keeps_preselected_radio(s, tmp_db):
    with tmp_db.db() as c:
        c.execute("INSERT INTO questions(norm_text, text, kind, answer, confirm_streak, auto, updated_at) "
                  "VALUES('willing to relocate','Willing to relocate?','short','No',3,1,'t')")
    click(s, "#aja-fill")
    wait(lambda: "Filled" in (ev(s, "() => document.getElementById('aja-msg').textContent") or ""))
    assert ev(s, "() => document.querySelector('input[name=reloc]:checked').value") == "y"


# ---- human-style filling: Claude reads the step after the rules ----
from app.ai_models import PageRead, ReadItem

ARIA = (FIX / "easy_apply_aria.html").as_uri()


def _item(question, controls, do, value, source="guess", note="assumed"):
    return ReadItem(question=question, controls=controls, do=do, value=value, source=source, note=note)


def _by_label(outline, label):
    import re
    m = re.search(r'\[(c\d+)\] [a-z_]+ "' + re.escape(label), outline)
    return m.group(1) if m else None


@pytest.fixture
def aria(tmp_db, tmp_path, monkeypatch):
    """A step with an ARIA radio group the scan misses; picking Yes reveals a follow-up box."""
    monkeypatch.setattr(onsite, "site_for", lambda url: "linkedin" if url.startswith("file:") else None)
    tmp_db.save_profile({"first_name": "Jordan"})
    calls = []

    def reader(outline, profile, saved, resume, job, client=None):
        calls.append(outline)
        out = []
        sp = _by_label(outline, "Will you need visa sponsorship?")
        if sp and "(new)" not in outline:
            out.append(_item("Will you need visa sponsorship?", [sp], "press", "Yes"))
        why = _by_label(outline, "Which visa do you need?")
        if why:
            out.append(_item("Which visa do you need?", [why], "type", "F-1 OPT", note="from the resume"))
        return PageRead(items=out, disagree=[])
    holder = {}

    def launch(p, profile_dir):
        kw = {"executable_path": EXE} if EXE else {}
        return p.chromium.launch_persistent_context(str(tmp_path / "prof2"), headless=True, **kw)
    a = onsite.OnsiteAssistant(lambda: holder["s"], lookup=lambda l, t: Lookup(None, "short", None, False),
                               reader=reader)
    sess = filler.BrowserSession(launcher=launch, hosts=None, assistant=a)
    holder["s"] = sess
    sess.open_site(ARIA)
    yield sess, calls, a
    sess.close()
    sess._thread.join(timeout=15)


def aev(s, js):
    pg = s.call(lambda ctx: next(p for p in ctx.pages if p.url == ARIA))
    return s.call(lambda ctx: pg.evaluate(js))


def aclick(s, sel):
    pg = s.call(lambda ctx: next(p for p in ctx.pages if p.url == ARIA))
    s.call(lambda ctx: pg.click(sel))


def _filled(s):
    return wait(lambda: "Filled" in (aev(s, "() => document.getElementById('aja-msg').textContent") or "")
                and aev(s, "() => document.getElementById('aja-msg').textContent"))


def test_claude_fills_missed_question_and_followup_and_flags_guesses(aria):
    s, calls, _ = aria
    aclick(s, "#aja-fill")
    msg = _filled(s)
    assert aev(s, "() => document.getElementById('fn').value") == "Jordan"  # the rule, first
    assert aev(s, "() => document.querySelector('[role=radio][aria-checked=true]').textContent") == "Yes"
    assert aev(s, "() => document.getElementById('why').value") == "F-1 OPT"  # the follow-up, read again
    assert len(calls) == 2 and "(new)" in calls[1]
    assert 'rule: your Profile first_name' in calls[0]
    assert "Jordan" not in calls[0]  # contact values never go to Claude
    title = aev(s, "() => document.getElementById('why').title")
    assert title == "Claude's guess: from the resume"
    assert "255, 136, 0" in aev(s, "() => getComputedStyle(document.getElementById('why')).outlineColor")
    assert "2 are Claude's guesses" in msg


def test_next_saves_confirmed_guess(aria, tmp_db):
    s, _, _ = aria
    aclick(s, "#aja-fill")
    _filled(s)
    aclick(s, "#next")

    def saved():
        with tmp_db.db() as c:
            return {r["text"]: r["answer"] for r in c.execute("SELECT text, answer FROM questions")}
    got = wait(lambda: "Which visa do you need?" in saved() and saved())
    assert got["Which visa do you need?"] == "F-1 OPT"
    assert got["Will you need visa sponsorship?"] == "Yes"


def test_fill_without_claude_is_unchanged(tmp_db, tmp_path, monkeypatch):
    from app import ai
    monkeypatch.setattr(onsite, "site_for", lambda url: "linkedin" if url.startswith("file:") else None)
    tmp_db.save_profile({"first_name": "Jordan"})

    def reader(*a, **k):
        raise ai.AIStop("Out of Claude usage.")
    holder = {}

    def launch(p, profile_dir):
        kw = {"executable_path": EXE} if EXE else {}
        return p.chromium.launch_persistent_context(str(tmp_path / "prof3"), headless=True, **kw)
    a = onsite.OnsiteAssistant(lambda: holder["s"], lookup=lambda l, t: Lookup(None, "short", None, False),
                               reader=reader)
    sess = filler.BrowserSession(launcher=launch, hosts=None, assistant=a)
    holder["s"] = sess
    sess.open_site(ARIA)
    try:
        aclick(sess, "#aja-fill")
        msg = _filled(sess)
        assert aev(sess, "() => document.getElementById('fn').value") == "Jordan"
        assert aev(sess, "() => document.querySelectorAll('[role=radio][aria-checked=true]').length") == 0
        assert "Claude" not in msg.split(".")[0] and "guess" not in msg
    finally:
        sess.close()
        sess._thread.join(timeout=15)
