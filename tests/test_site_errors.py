"""When the site refuses Next: fix what it flagged, retry once, and save the fix only when Next then moves."""
from app import fieldfix, runner
from app.filler import Field
from tests.test_multipage import Pages
from tests.test_runner import COLOR, make_run, seed, states, wait_for

PHONE_FIX = {"fix": "digits", "pattern": "(XXX) XXX-XXXX", "text": ""}


class Flagging(Pages):
    def __init__(self, steps, pending=(), flagged=(), alerts=(), **kw):
        super().__init__(steps, **kw)
        self.pending, self.flagged, self.alerts, self.asked = list(pending), list(flagged), list(alerts), []

    def fix_site_errors(self, job_id, items, fixer=None):
        self.asked.append([(f.label, v) for f, v in items])
        return self.pending, self.flagged, self.alerts


def _run(tmp_db, fake):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.save_review(ids[0], {f"a_{ids[0]}_0": "blue"})
    return ids[0], run


def test_fixed_then_next_moves_and_fix_is_saved(tmp_db):
    fake = Flagging([("stuck", []), ("final", [])], pending=[("jobs.x.com", COLOR, PHONE_FIX)], fields=[COLOR])
    jid, run = _run(tmp_db, fake)
    wait_for(lambda: states(run).get(jid) == "done")
    assert fake.asked == [[("Favorite color", "blue")]]
    assert fieldfix.saved_fix("jobs.x.com", "Favorite color", "text") == PHONE_FIX


def test_fix_that_doesnt_help_is_not_saved_and_named(tmp_db):
    fake = Flagging([("stuck", []), ("stuck", [])], pending=[("jobs.x.com", COLOR, PHONE_FIX)], fields=[COLOR])
    jid, run = _run(tmp_db, fake)
    wait_for(lambda: (tmp_db.get_job(jid)["prep_error"] or "").startswith(runner.NEXT_STUCK))
    assert "Favorite color: the site still refused it" in tmp_db.get_job(jid)["prep_error"]
    assert fieldfix.field_fixes() == []


def test_stop_names_what_the_site_said(tmp_db):
    fake = Flagging([("stuck", [])], flagged=[("Pronouns", "This field is required")], fields=[COLOR])
    jid, run = _run(tmp_db, fake)
    wait_for(lambda: "Pronouns: This field is required" in (tmp_db.get_job(jid)["prep_error"] or ""))


def test_page_alert_used_when_no_field_is_flagged(tmp_db):
    fake = Flagging([("stuck", [])], alerts=["Please accept the terms."], fields=[COLOR])
    jid, run = _run(tmp_db, fake)
    wait_for(lambda: "The site flagged: Please accept the terms." in (tmp_db.get_job(jid)["prep_error"] or ""))
