"""The job posting only shows an "Apply" button: click through to the form, never click a real submit."""
import shutil
from pathlib import Path

import pytest

from app import filler, runner
from tests.test_runner import FakeSession, make_run, seed, states, wait_for

FORMS = Path(__file__).parent / "fixtures" / "forms"
EXE = shutil.which("google-chrome") or shutil.which("chromium")


def test_looks_like_application():
    F = filler.Field
    assert not filler.looks_like_application([F("#q", "Search jobs", "search")])
    assert not filler.looks_like_application([F("#e", "Email for job alerts", "email")])
    assert filler.looks_like_application([F("#f", "First Name", "text")])
    assert filler.looks_like_application([F("#r", "Resume", "file")])


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr(filler, "account_email", lambda: "")
    def launch(p, profile_dir):
        kw = {"executable_path": EXE} if EXE else {}
        return p.chromium.launch_persistent_context(str(tmp_path / "prof"), headless=True, **kw)
    s = filler.BrowserSession(launcher=launch)
    yield s
    s.close()
    s._thread.join(timeout=15)  # let Chrome shut down before the timing-sensitive runner tests


def _job(name, jid=1):
    return {"id": jid, "url": (FORMS / name).as_uri(), "apply_url": None, "apply_mode": "auto"}


def test_follows_apply_link_to_form(session):
    fields = session.open_job(_job("posting_link.html"))
    assert any("First Name" in f.label for f in fields)
    assert session.call(lambda ctx: session._pages[1].url).endswith("greenhouse.html")
    assert session.call(lambda ctx: len(ctx.pages)) <= 2  # target=_blank didn't leave an extra tab


def test_clicks_apply_button_but_never_submit(session):
    fields = session.open_job(_job("posting_button.html"))
    labels = {f.label for f in fields}
    assert "First Name" in labels and "Resume" in labels
    page_state = session.call(lambda ctx: session._pages[1].evaluate(
        "() => [window.SUBMITTED || 0, !!document.getElementById('fn')]"))
    assert page_state == [0, True]


def test_page_with_no_form_returns_no_fields(session):
    assert session.open_job(_job("posting_none.html")) == []


def test_application_form_is_left_alone(session):
    fields = session.open_job(_job("greenhouse.html"))
    assert len(fields) > 3


class NoFormSession(FakeSession):
    def open_job(self, job):
        self.opened.append(job["external_id"])
        return []


def test_no_form_goes_to_later_with_clear_message(tmp_db):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, NoFormSession())
    wait_for(lambda: tmp_db.get_job(ids[0])["prep_error"] == runner.NO_FORM)
    assert states(run)[ids[0]] == "error"


def test_workday_style_apply_then_apply_manually_reaches_sign_in(session):
    fields = session.open_job(_job("workday_posting.html"))
    assert filler.needs_sign_in(fields)
    assert session.call(lambda ctx: session._pages[1].url).endswith("workday_signin.html")


class SignInSession(FakeSession):
    def open_job(self, job):
        return [filler.Field("#e", "Email Address", "email"), filler.Field("#p", "Password", "password")]


def test_sign_in_wall_goes_to_later_with_clear_message(tmp_db):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, SignInSession())
    wait_for(lambda: tmp_db.get_job(ids[0])["prep_error"] == runner.SIGN_IN)
    assert states(run)[ids[0]] == "error"


def test_workday_late_loading_box_picks_apply_manually(session):
    fields = session.open_job(_job("workday_late.html"))
    assert filler.needs_sign_in(fields)
    assert session.call(lambda ctx: session._pages[1].evaluate("() => window.AUTOFILL || 0")) == 0


def test_workday_given_name_counts_as_application():
    assert filler.looks_like_application([filler.Field("#g", "Given Name(s)", "text")])


def test_generated_password_meets_usual_rules():
    import re
    pw = filler.generate_password()
    assert len(pw) == 16 and all(re.search(p, pw) for p in ("[A-Z]", "[a-z]", "[0-9]", "[^A-Za-z0-9]"))
    assert pw != filler.generate_password()


def _account(monkeypatch, passwords):
    made = []
    monkeypatch.setattr(filler, "account_email", lambda: "c@example.com")
    monkeypatch.setattr(filler, "known_passwords", lambda host: list(passwords))
    monkeypatch.setattr(filler, "remember_account", lambda host, email, pw, job_id=None: made.append((email, pw)))
    monkeypatch.setattr(filler, "has_account", lambda host: False)
    return made


def _job_url(name, frag=""):
    return {"id": 1, "url": (FORMS / name).as_uri() + frag, "apply_url": None, "apply_mode": "auto"}


def test_signs_in_with_known_password(session, monkeypatch):
    made = _account(monkeypatch, ["wrong-one", "Secret1!"])
    fields = session.open_job(_job_url("workday_account.html", "#pw=Secret1!"))
    assert filler.looks_like_application(fields) and made == []
    assert session.call(lambda ctx: session._pages[1].evaluate("() => window.SIGNED_IN")) == "c@example.com"


def test_creates_account_with_generated_password_and_saves_it(session, monkeypatch):
    made = _account(monkeypatch, [])
    fields = session.open_job(_job_url("workday_account.html"))
    assert filler.looks_like_application(fields)
    created = session.call(lambda ctx: session._pages[1].evaluate("() => window.CREATED"))
    assert made and created == list(made[0]) and made[0][0] == "c@example.com"


def test_created_account_shown_on_profile(tmp_db):
    from fastapi.testclient import TestClient
    from app.main import app
    tmp_db.save_site_account("acme.wd5.myworkdayjobs.com", "c@example.com", "Pw-1234abcdXYZ!", 7)
    html = TestClient(app).get("/profile").text
    assert "acme.wd5.myworkdayjobs.com" in html and "Pw-1234abcdXYZ!" in html
    assert tmp_db.site_account_for_job(7)["password"] == "Pw-1234abcdXYZ!"


def test_profile_saves_and_forgets_own_password(tmp_db):
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    c.post("/profile", data={"site_login_email": "c@example.com", "site_login_password": "Mine1!"})
    assert tmp_db.get_setting("site_login_password", "") == "Mine1!"
    assert "Mine1!" not in c.get("/profile").text
    c.post("/profile", data={"site_login_email": "c@example.com", "site_login_password": ""})
    assert tmp_db.get_setting("site_login_password", "") == "Mine1!"
    c.post("/profile", data={"site_login_clear": "1"})
    assert tmp_db.get_setting("site_login_password", "") == ""


def test_continue_picks_up_from_the_tab_without_reloading(session):
    job = _job("posting_none.html")
    assert session.open_job(job) == []
    session.call(lambda ctx: session._pages[1].goto((FORMS / "greenhouse.html").as_uri()))  # C fixes it by hand
    fields = session.open_job({**job, "_continue": True})
    assert any("First Name" in f.label for f in fields)
    assert session.call(lambda ctx: session._pages[1].url).endswith("greenhouse.html")


def test_continue_with_nothing_useful_in_tab_starts_over(session):
    job = _job("posting_link.html")
    session.open_job(job)
    session.call(lambda ctx: session._pages[1].goto((FORMS / "posting_none.html").as_uri()))
    fields = session.open_job({**job, "_continue": True})
    assert any("First Name" in f.label for f in fields)


def test_never_creates_a_second_account(session, monkeypatch):
    made = _account(monkeypatch, ["not-it"])
    monkeypatch.setattr(filler, "has_account", lambda host: True)
    fields = session.open_job(_job_url("workday_account.html", "#pw=Real1!"))
    assert filler.needs_sign_in(fields) and made == []
    assert session.call(lambda ctx: session._pages[1].evaluate("() => window.CREATED || null")) is None


def test_signs_in_with_created_account_after_verification(session, monkeypatch):
    made = _account(monkeypatch, ["Made-1234!"])
    monkeypatch.setattr(filler, "has_account", lambda host: True)
    fields = session.open_job({**_job_url("workday_account.html", "#pw=Made-1234!"), "_continue": True})
    assert filler.looks_like_application(fields) and made == []


def test_continue_button_requeues_from_tab(tmp_db, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from tests.conftest import make_job
    seen = []

    class Rec(NoFormSession):
        def open_job(self, job):
            seen.append(dict(job).get("_continue"))
            return []
    monkeypatch.setattr(filler, "session", lambda: Rec())
    runner.close()
    tmp_db.upsert_job(make_job())
    jid = tmp_db.list_jobs()[0]["id"]
    tmp_db.update_job(jid, prep_error="stuck")
    c = TestClient(app)
    assert "/jobs/%d/continue" % jid in c.get("/review").text
    c.post(f"/jobs/{jid}/continue")
    wait_for(lambda: seen == [True])
    runner.close()


def test_try_again_prepares_the_job_again(tmp_db, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from tests.conftest import make_job
    seen = []

    class Rec(NoFormSession):
        def open_job(self, job):
            seen.append(dict(job).get("_continue"))
            return []
    monkeypatch.setattr(filler, "session", lambda: Rec())
    runner.close()
    tmp_db.upsert_job(make_job())
    jid = tmp_db.list_jobs()[0]["id"]
    tmp_db.update_job(jid, prep_error="stuck")
    r = TestClient(app).post(f"/later/{jid}/retry", follow_redirects=False)
    assert r.headers["location"] == f"/review/{jid}"
    wait_for(lambda: seen == [None])
    runner.close()


def test_autofill_chosen_when_resume(session):
    fields = session.open_job(_job("workday_autofill.html"), prefer_autofill=True)
    assert [(f.label, f.field_type) for f in fields] == [("Upload Resume", "file")]
    assert session.call(lambda ctx: session._pages[1].evaluate("() => window.PATH")) == "autofill"


def test_no_resume_keeps_apply_manually(session):
    fields = session.open_job(_job("workday_autofill.html"))
    assert [f.label for f in fields] == ["Given Name(s)"]
    assert session.call(lambda ctx: session._pages[1].evaluate("() => window.PATH")) == "manual"


def test_existing_account_forgets_made_up_password(session, monkeypatch):
    made = _account(monkeypatch, [])
    forgot = []
    monkeypatch.setattr(filler, "forget_account", lambda host: forgot.append((host, len(made))))
    fields = session.open_job(_job_url("workday_account.html", "#exists"))
    assert filler.needs_sign_in(fields)
    assert len(made) == 1 and forgot == [("", 1)]  # saved before the click, forgotten once the site said it exists


def test_new_account_is_kept(session, monkeypatch):
    made = _account(monkeypatch, [])
    forgot = []
    monkeypatch.setattr(filler, "forget_account", lambda host: forgot.append(host))
    fields = session.open_job(_job_url("workday_account.html"))
    assert filler.looks_like_application(fields) and made and forgot == []


def test_forget_account_drops_only_what_the_app_made(tmp_db):
    tmp_db.save_site_account("a.example", "c@x.com", "Made-1!")
    tmp_db.save_site_account("b.example", "c@x.com", "Mine-1!", made_by="you")
    filler.forget_account("a.example")
    filler.forget_account("b.example")
    assert tmp_db.site_account("a.example") is None and tmp_db.site_account("b.example")
