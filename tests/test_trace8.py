"""Built from C's trace8 (2026-12-13 batch): every job had a problem.

- Oracle (two jobs): a hidden file box on the posting page made the posting count as the application form, so APPLY
  NOW was never clicked; then APPLY NOW read as the page's Submit, so the job was marked done on the posting.
- ByteDance: the sign-in page needs an account the app has no password for; the app said "the account it made",
  though it made none.
- Amazon: Claude saw the password page and said "sign in", but there's no saved password for the site, so the app
  stopped with "a page it doesn't recognize" instead of saying what it needs.
- Northrop Grumman (Workday): resume autofill drew a Work Experience entry with the company but no Job Title; the
  entry wasn't matched to the library (the title was missing from the comparison), so it was left with an empty
  required Job Title and the app moved on without telling C.
"""
import pytest

from app import filler, metrics, runner, sections
from app.ai_models import PageVerdict
from app.filler import Field
from tests.test_apply_click import _job, session  # noqa: F401  (browser fixture)
from tests.test_oclc_trace import CHOICE, Choice
from tests.test_runner import FakeSession, make_run, seed, states, wait_for
from tests.test_web import client  # noqa: F401  (web fixture)
from tests.test_sections import JOBS, _open, _vals, browser, page  # noqa: F401  (browser fixtures)


# ---- Oracle ----
def test_hidden_file_box_on_a_posting_doesnt_stop_apply_now_being_clicked(session):  # noqa: F811
    fields = session.open_job(_job("oracle_posting.html"))
    assert any("First Name" in f.label for f in fields)
    assert session.call(lambda ctx: session._pages[1].url).endswith("greenhouse.html")


def test_lone_unlabelled_file_box_is_a_weak_sign_of_a_form():
    assert filler.weak_application([Field("#f", "", "file")])
    assert not filler.weak_application([Field("#f", "Resume", "file")])
    assert not filler.weak_application([Field("#f", "", "file"), Field("#n", "First Name", "text")])


# ---- ByteDance ----
EMAIL = Field("#em", "Email", "text")
PASSWORD = Field("#pw", "Password", "password")


class SignIn(FakeSession):
    def open_job(self, job):
        return [EMAIL, PASSWORD, Field("#code", "Enter Email Verification Code", "text")]


def test_sign_in_with_no_password_for_the_site_says_what_is_needed(tmp_db, monkeypatch):
    monkeypatch.setattr(filler, "account_email", lambda: "me@example.com")
    monkeypatch.setattr(filler, "known_passwords", lambda host: [])
    monkeypatch.setattr(filler, "has_account", lambda host: False)
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, SignIn())
    wait_for(lambda: tmp_db.get_job(ids[0])["prep_error"] == runner.NO_PASSWORD)
    assert states(run)[ids[0]] == "error"


def test_sign_in_on_a_site_where_the_app_made_the_account_keeps_the_verify_message(tmp_db, monkeypatch):
    monkeypatch.setattr(filler, "account_email", lambda: "me@example.com")
    monkeypatch.setattr(filler, "known_passwords", lambda host: ["pw"])
    monkeypatch.setattr(filler, "has_account", lambda host: True)
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, SignIn())
    wait_for(lambda: tmp_db.get_job(ids[0])["prep_error"] is not None)
    assert tmp_db.get_job(ids[0])["prep_error"] == runner.SIGN_IN_FAILED


# ---- Amazon ----
AMAZON_PW = dict(CHOICE, host="atozpublic.idprism-auth.amazon.com", path="/", headings=["Enter your password"],
                 buttons=["Forgot Password", "Continue"], inputs=[["username", "text"], ["Password", "password"]])


def test_password_page_with_no_saved_password_says_so(tmp_db, monkeypatch):
    monkeypatch.setattr(filler, "account_email", lambda: "me@example.com")
    monkeypatch.setattr(filler, "known_passwords", lambda host: [])
    monkeypatch.setattr(filler, "has_account", lambda host: False)
    monkeypatch.setattr(runner, "classify_page",
                        lambda snap, keys=(): PageVerdict(kind="sign_in", action="sign_in", note="Password page"))
    fake = Choice()
    fake.snapshot_page = lambda job_id: dict(AMAZON_PW)
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: tmp_db.get_job(ids[0])["prep_error"] is not None)
    assert fake.acts == []
    assert tmp_db.get_job(ids[0])["prep_error"] == runner.NO_PASSWORD


# ---- Northrop Grumman ----
def test_autofilled_entry_with_company_but_no_title_is_matched_and_gets_its_title(page):  # noqa: F811
    _open(page, frag="#notitle")
    report = sections.fill_sections(page, [], JOBS[:1])
    assert page.evaluate("() => document.querySelectorAll('#wb .blk').length") == 1  # no second Acme entry
    assert _vals(page, ["jt-1", "co-1"]) == ["Software Engineering Intern", "Acme Corp"]
    assert report.fixed == ["Software Engineering Intern, Acme Corp"] and report.problems == []


def test_entry_on_the_form_with_no_title_and_no_match_is_a_problem(page):  # noqa: F811
    _open(page, frag="#stranger")
    report = sections.fill_sections(page, [], JOBS[:1])
    assert report.unmatched == ["Initech"]
    assert any("Initech" in p and "Job Title" in p for p in report.problems)


# ---- Stats: Check again / Mark last run as failed ----
def _runs(db):
    with db.db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM app_runs ORDER BY id")]


def test_mark_last_run_failed_moves_it_out_of_reached_submit(tmp_db):
    runner.Slot(21, "Engineer", "Oracle").state = "done"
    assert metrics.last_outcome(21) == "ready_for_you"
    assert metrics.mark_failed(21) is True
    assert _runs(tmp_db)[0]["outcome"] == "failed"
    s = metrics.summary(None)["apps"]
    assert s["reached_submit"] == 0 and s["failed"] == 1


def test_mark_failed_with_no_run_does_nothing(tmp_db):
    assert metrics.mark_failed(22) is False and _runs(tmp_db) == []


def test_after_mark_failed_the_next_try_is_a_new_run(tmp_db):
    slot = runner.Slot(23, "Engineer", "Oracle")
    slot.state = "done"
    metrics.mark_failed(23)
    runner.Slot(23, "Engineer", "Oracle").state = "opening"  # Check again
    got = _runs(tmp_db)
    assert [r["outcome"] for r in got] == ["failed", None]


class Done(FakeSession):
    """The form's only page goes straight to the Submit-only page, like the Oracle posting did."""
    def next_page(self, job_id):
        return "final", []


def test_check_again_marks_the_run_failed_and_opens_the_job_again(tmp_db):
    fake = Done()
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, fake)
    jid = ids[0]
    wait_for(lambda: states(run).get(jid) == "ready")
    run.save_review(jid, {})
    wait_for(lambda: states(run).get(jid) == "done")
    run.add_job(run.check_again(jid))  # what Review's Check again does (or it starts a run of one)
    wait_for(lambda: len(fake.opened) == 2)
    assert _runs(tmp_db)[0]["outcome"] == "failed"
    assert len(_runs(tmp_db)) == 2


def test_check_again_refuses_a_job_that_isnt_done(tmp_db):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, FakeSession())
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    with pytest.raises(runner.NotReady):
        run.check_again(ids[0])


# ---- the web pages ----
def test_job_page_offers_mark_failed_and_it_moves_the_run(client, tmp_db):
    ids = seed(tmp_db, 1)
    jid = ids[0]
    runner.Slot(jid, "Engineer", "Oracle").state = "done"
    assert "Mark last run as failed" in client.get(f"/jobs/{jid}").text
    r = client.post(f"/jobs/{jid}/mark-failed", follow_redirects=False)
    assert r.status_code == 303 and metrics.last_outcome(jid) == "failed"
    page_ = client.get(f"/jobs/{jid}").text
    assert "Mark last run as failed" not in page_ and "counts this job's last run as stopped" in page_


def test_review_offers_check_again_for_a_done_job(client, tmp_db):
    fake = Done()
    ids = seed(tmp_db, 2)
    run = make_run(tmp_db, ids, 2, fake)  # the other job waits on Review, so the run is still going
    jid = ids[0]
    wait_for(lambda: states(run).get(jid) == "ready" and states(run).get(ids[1]) == "ready")
    run.save_review(jid, {})
    wait_for(lambda: states(run).get(jid) == "done")
    assert f"/review/{jid}/check-again" in client.get("/review").text
    r = client.post(f"/review/{jid}/check-again", follow_redirects=False)
    assert r.status_code == 303
    wait_for(lambda: len(fake.opened) == 3)
    assert metrics.summary(None)["apps"]["failed"] == 1
