"""Unknown pages: a short page summary, a layout fingerprint, safe actions, Claude's verdict, remembered pages."""
import shutil
from pathlib import Path

import pytest

from app import filler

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


def _open(session, name):
    return session.open_job({"id": 1, "url": (FORMS / name).as_uri(), "apply_url": None, "apply_mode": "auto"})


# ---- Task 1: snapshot, fingerprint, act ----
def test_snapshot_lists_buttons_and_inputs_without_values(session):
    _open(session, "odd_next.html")
    snap = session.snapshot_page(1)
    assert snap["buttons"] == ["Go on"]
    assert snap["inputs"] == [["Email", "email"]]
    assert snap["headings"] == ["Step 2 of 4"]
    assert "me@x.com" not in str(snap)


def _snap(**kw):
    base = {"host": "a.com", "path": "/x", "title": "T", "headings": ["Sign in 2"], "buttons": ["Next", "Help"],
            "inputs": [["Email", "email"]], "text": "hi"}
    return {**base, **kw}


def test_fingerprint_ignores_digits_and_order_not_host():
    fp = filler.page_fingerprint
    assert fp(_snap()) == fp(_snap(headings=["Sign in 7"], buttons=["Help", "Next"], text="other"))
    assert fp(_snap()) != fp(_snap(host="b.com"))
    assert fp(_snap()) != fp(_snap(buttons=["Next"]))


def test_final_words_are_never_safe():
    assert filler.is_final_text("Submit application")
    assert filler.is_final_text("Apply now")
    assert filler.is_final_text("Send")
    assert not filler.is_final_text("Next →")
    assert not filler.is_final_text("Go on")


def test_act_click_moves_to_next_page(session):
    _open(session, "odd_next.html")
    outcome, fields = session.act_on_page(1, "click", "Go on")
    assert outcome == "next" and [f.label for f in fields] == ["Why do you want to work here?"]


def test_act_refuses_final_button(session):
    _open(session, "multipage.html")
    with pytest.raises(ValueError):
        session.act_on_page(1, "click", "Submit")


# ---- Task 2: Claude's verdict ----
def test_classify_page_sends_summary_and_returns_verdict(tmp_db):
    from app import ai
    from app.ai_models import PageVerdict
    from tests.fakeai import FakeClient
    v = PageVerdict(kind="email_step", action="click", button="Go on", note="Email step before the questions")
    fake = FakeClient(default=v)
    assert ai.classify_page(_snap(title="Join us", buttons=["Go on", "Help"]), client=fake) == v
    sent = fake.calls[0]["messages"][0]["content"]
    assert "Join us" in sent and "Go on" in sent and "Email" in sent
    assert fake.calls[0]["model"] == ai.score_model()


# ---- Task 3: remembered pages ----
def test_page_patterns_round_trip(tmp_db):
    db = tmp_db
    assert db.page_pattern("a.com", "fp1") is None
    db.save_page_pattern("a.com", "fp1", "email_step", "click", "Go on", "Email step")
    p = db.page_pattern("a.com", "fp1")
    assert (p["action"], p["button"], p["note"], p["uses"]) == ("click", "Go on", "Email step", 0)
    db.use_page_pattern("a.com", "fp1")
    assert db.page_pattern("a.com", "fp1")["uses"] == 1
    assert [x["host"] for x in db.page_patterns()] == ["a.com"]
    db.forget_page_pattern("a.com", "fp1")
    assert db.page_pattern("a.com", "fp1") is None
