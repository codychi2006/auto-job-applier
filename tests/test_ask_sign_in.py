"""A job stopped at a sign-in asks C for the site's sign-in, saves it and carries on; saved sign-ins export as text."""
from fastapi.testclient import TestClient

from app import filler, runner
from tests.conftest import make_job
from tests.test_apply_click import NoFormSession, SignInSession
from tests.test_runner import make_run, seed, states, wait_for


def test_site_account_made_by_defaults_to_app_and_records_you(tmp_db):
    tmp_db.save_site_account("a.example", "c@x.com", "Made-1!", 3)
    assert tmp_db.site_account("a.example")["made_by"] == "app"
    tmp_db.save_site_account("b.example", "c@x.com", "Mine-1!", 3, made_by="you")
    assert tmp_db.site_account("b.example")["made_by"] == "you"
    tmp_db.delete_site_account("a.example")
    assert tmp_db.site_account("a.example") is None and tmp_db.site_account("b.example")


class HostSignIn(SignInSession):
    def snapshot_page(self, job_id):
        return {"host": "acme.wd5.myworkdayjobs.com"}


def test_sign_in_stop_records_the_sign_in_host(tmp_db):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, HostSignIn())
    wait_for(lambda: tmp_db.get_job(ids[0])["prep_error"] == runner.SIGN_IN)
    assert states(run)[ids[0]] == "error"
    assert tmp_db.get_job(ids[0])["signin_host"] == "acme.wd5.myworkdayjobs.com"


def test_sign_in_host_falls_back_to_job_url(tmp_db):
    ids = seed(tmp_db, 1)
    make_run(tmp_db, ids, 1, SignInSession())
    wait_for(lambda: tmp_db.get_job(ids[0])["prep_error"] == runner.SIGN_IN)
    assert tmp_db.get_job(ids[0])["signin_host"] == "boards.greenhouse.io"


def test_other_stops_record_no_sign_in_host(tmp_db):
    ids = seed(tmp_db, 1)
    make_run(tmp_db, ids, 1, NoFormSession())
    wait_for(lambda: tmp_db.get_job(ids[0])["prep_error"] == runner.NO_FORM)
    assert not tmp_db.get_job(ids[0])["signin_host"]


def _stopped(db, msg, host="h.example"):
    runner.close()
    db.upsert_job(make_job())
    jid = db.list_jobs()[0]["id"]
    db.update_job(jid, prep_error=msg, signin_host=host)
    return jid


def test_review_shows_sign_in_form_for_sign_in_stop(tmp_db):
    from app.main import app
    jid = _stopped(tmp_db, runner.NO_PASSWORD)
    html = TestClient(app).get("/review").text
    assert f'action="/jobs/{jid}/sign-in"' in html and "h.example" in html
    tmp_db.update_job(jid, prep_error=runner.NO_FORM)
    assert f'action="/jobs/{jid}/sign-in"' not in TestClient(app).get("/review").text


def test_sign_in_form_saves_and_continues(tmp_db, monkeypatch):
    from app.main import app
    seen = []

    class Rec(NoFormSession):
        def open_job(self, job):
            seen.append(dict(job).get("_continue"))
            return []
    monkeypatch.setattr(filler, "session", lambda: Rec())
    jid = _stopped(tmp_db, runner.SIGN_IN_FAILED)
    tmp_db.save_site_account("h.example", "c@x.com", "Made-up-1!", jid)  # the app's guess, which didn't work
    r = TestClient(app).post(f"/jobs/{jid}/sign-in", data={"email": " c@x.com ", "password": "Real-1!"},
                             follow_redirects=False)
    assert r.status_code in (302, 303)
    acct = tmp_db.site_account("h.example")
    assert (acct["email"], acct["password"], acct["made_by"], acct["job_id"]) == ("c@x.com", "Real-1!", "you", jid)
    wait_for(lambda: seen == [True])
    runner.close()


def test_sign_in_form_needs_a_password(tmp_db):
    from app.main import app
    jid = _stopped(tmp_db, runner.NO_PASSWORD)
    r = TestClient(app).post(f"/jobs/{jid}/sign-in", data={"email": "c@x.com", "password": ""})
    assert r.status_code == 400 and tmp_db.site_account("h.example") is None


def test_sign_in_form_needs_a_sign_in_stop(tmp_db):
    from app.main import app
    jid = _stopped(tmp_db, runner.NO_FORM, host=None)
    r = TestClient(app).post(f"/jobs/{jid}/sign-in", data={"email": "c@x.com", "password": "x"})
    assert r.status_code == 409 and not tmp_db.site_accounts()


def test_saved_sign_in_is_never_replaced_by_a_new_account(tmp_db):
    tmp_db.save_site_account("h.example", "c@x.com", "Real-1!", None, made_by="you")
    assert filler.has_account("h.example") and filler.known_passwords("h.example")[0] == "Real-1!"


def test_export_lists_each_sign_in_block(tmp_db):
    from app.main import app
    tmp_db.set_setting("site_login_email", "c@x.com")
    tmp_db.set_setting("site_login_password", "Def1!")
    tmp_db.upsert_job(make_job(company="Acme"))
    jid = tmp_db.list_jobs()[0]["id"]
    tmp_db.save_site_account("acme.wd5.myworkdayjobs.com", "c@x.com", "Wd-1!", jid)
    tmp_db.save_site_account("amazon.jobs", "me@x.com", "Amz-1!", None, made_by="you")
    r = TestClient(app).get("/sign-ins.txt")
    blocks = r.text.split("\n\n")
    assert blocks[0] == "Default sign-in (sites without their own)\nc@x.com\nDef1!"
    assert "Acme (acme.wd5.myworkdayjobs.com)\nc@x.com\nWd-1!" in blocks
    assert "amazon.jobs\nme@x.com\nAmz-1!\n" in blocks or "amazon.jobs\nme@x.com\nAmz-1!" in blocks
    assert r.headers["cache-control"] == "no-store"
    assert 'filename="sign-ins.txt"' in r.headers["content-disposition"]


def test_export_with_nothing_saved(tmp_db):
    from app.main import app
    assert TestClient(app).get("/sign-ins.txt").text == "No saved sign-ins.\n"


def test_profile_links_export_and_warns(tmp_db):
    from app.main import app
    tmp_db.save_site_account("amazon.jobs", "me@x.com", "Amz-1!", None, made_by="you")
    html = TestClient(app).get("/profile").text
    assert "/sign-ins.txt" in html and "plain text" in html and "Saved sign-ins" in html
