import threading
import time

import pytest

from app import ai, answers, runner
from app.filler import TAB_CLOSED, Field
from tests.conftest import make_job

COLOR = Field("#c", "Favorite color", "text", required=True)
WHY = Field("#w", "Why do you want to work here?", "textarea", required=True)


def no_ai(label, ftype):
    return answers.lookup(label, ftype, matcher=lambda a, b: None, classifier=answers.rule_kind)


class FakeSession:
    def __init__(self, fields=None, manual=(), fail=(), prefill_fail=()):
        self.fields = fields or [COLOR, WHY]
        self.manual, self.fail, self.prefill_fail = set(manual), set(fail), set(prefill_fail)
        self.opened, self.prefilled, self.cleared, self.filled = [], [], [], []
        self.tab = {}

    def open_job(self, job):
        self.opened.append(job["external_id"])
        if job["external_id"] in self.manual:
            return None
        if job["external_id"] in self.fail:
            raise RuntimeError("page didn't load")
        return list(self.fields)

    def prefill_job(self, job_id, plan, values, resume_path):
        if job_id in self.prefill_fail:
            raise RuntimeError(TAB_CLOSED)
        self.prefilled.append((job_id, dict(values)))
        self.tab.setdefault(job_id, {}).update(values)

    def read_job(self, job_id, fields):
        return {f.selector: self.tab.get(job_id, {}).get(f.selector, "") for f in fields}

    def clear_job(self, job_id, fields):
        self.cleared.append((job_id, [f.selector for f in fields]))

    def fill_job(self, job_id, plan, values, resume_path, cover=None, drafted=None):
        self.filled.append((job_id, dict(values), set(drafted or ())))


def seed(db, n):
    for i in range(n):
        db.upsert_job(make_job(external_id=str(i), title=f"Job {i}"))
    return [db.job_id_for("greenhouse:acme", str(i)) for i in range(n)]


def make_run(db, ids, size, fake, lookup=no_ai):
    def next_job(exclude):
        for i in ids:
            if i not in exclude:
                return db.get_job(i)
        return None
    runner.close()
    return runner.start_run(size, next_job, lookup, profile=lambda: {}, resume_path=lambda: None,
                            session=lambda: fake)


def wait_for(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    raise AssertionError("condition not reached")


def states(run):
    return {s["job_id"]: s["state"] for s in run.snapshot()["slots"]}


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    runner.close()


def test_keeps_n_in_progress_and_refills_after_review(tmp_db):
    ids = seed(tmp_db, 5)
    fake = FakeSession()
    run = make_run(tmp_db, ids, 2, fake)
    wait_for(lambda: list(states(run).values()) == ["ready", "ready"])
    time.sleep(0.1)
    assert fake.opened == ["0", "1"]
    run.save_review(ids[0], {f"a_{ids[0]}_0": "blue", f"a_{ids[0]}_1": "I like it"})
    wait_for(lambda: states(run).get(ids[2]) in ("ready", "done"))  # answers given once are trusted: it may go on
    assert states(run)[ids[0]] == "done"  # forms the answers now cover go on by themselves, so more may open


def test_manual_and_error_go_to_later_without_holding_slot(tmp_db):
    ids = seed(tmp_db, 4)
    fake = FakeSession(manual={"0"}, fail={"1"})
    run = make_run(tmp_db, ids, 2, fake)
    wait_for(lambda: states(run).get(ids[2]) == "ready" and states(run).get(ids[3]) == "ready")
    assert states(run)[ids[0]] == "manual" and states(run)[ids[1]] == "error"
    assert tmp_db.get_job(ids[0])["apply_mode"] == "manual"
    assert "didn't load" in tmp_db.get_job(ids[1])["prep_error"]


def test_prefill_uses_prefill_values(tmp_db):
    answers.record("Favorite color", "text", "blue", "new", None)
    ids = seed(tmp_db, 1)
    fake = FakeSession()
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    assert fake.prefilled == [(ids[0], {"#c": "blue"})]


def test_lookups_run_in_parallel(tmp_db):
    tmp_db.set_setting("parallel_lookups", "3")
    fields = [Field(f"#f{i}", f"Question {i}", "text", required=True) for i in range(6)]
    lock, now, peak, release = threading.Lock(), [0], [0], threading.Event()

    def slow(label, ftype):
        with lock:
            now[0] += 1
            peak[0] = max(peak[0], now[0])
        release.wait(3)
        with lock:
            now[0] -= 1
        return no_ai(label, ftype)
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, FakeSession(fields=fields), lookup=slow)
    wait_for(lambda: peak[0] == 3)
    time.sleep(0.1)
    assert peak[0] == 3
    release.set()
    wait_for(lambda: states(run).get(ids[0]) == "ready")


def test_stop_error_switches_to_no_ai(tmp_db):
    calls = []

    def limited(label, ftype):
        calls.append(label)
        raise ai.AIStop("You've hit your Claude plan's usage limit.")
    ids = seed(tmp_db, 2)
    run = make_run(tmp_db, ids, 2, FakeSession(), lookup=limited)
    wait_for(lambda: list(states(run).values()) == ["ready", "ready"])
    assert "usage limit" in run.snapshot()["notice"]
    assert len(calls) <= 2  # later lookups don't call Claude


def guess(label, ftype, answer):
    """A saved answer C skipped since, so it waits for C's confirmation again."""
    qid = answers.record(label, ftype, answer, "new", None)
    answers.record(label, ftype, answer, "cancelled", None, qid)
    return qid


def test_save_review_records_like_before(tmp_db):
    guess("Favorite color", "text", "blue")
    ids = seed(tmp_db, 1)
    fake = FakeSession()
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    j = ids[0]
    run.save_review(j, {f"a_{j}_0": "blue", f"a_{j}_1": "Rockets", f"drafted_{j}_1": "1"})
    assert answers.list_short()[0]["confirm_streak"] == 1
    assert len(answers.writing_history()) == 1
    assert fake.filled == [(j, {"#w": "Rockets"}, {"#w"})]  # "#c" was already prefilled with the same value
    assert tmp_db.get_job(j)["status"] == "ready"


def test_skip_clears_only_untouched_prefill(tmp_db):
    guess("Favorite color", "text", "blue")
    answers.record("Why do you want to work here?", "textarea", "Old essay", "new", None)
    ids = seed(tmp_db, 1)
    fake = FakeSession()
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    j = ids[0]
    fake.tab[j]["#w"] = "C typed this in the tab"
    run.save_review(j, {f"skip_{j}_0": "on", f"skip_{j}_1": "on"})
    assert fake.cleared == [(j, ["#c"])]
    assert answers.list_short()[0]["confirm_streak"] == 0


def test_answer_carries_to_other_ready_form(tmp_db):
    ids = seed(tmp_db, 2)
    fake = FakeSession()
    run = make_run(tmp_db, ids, 2, fake)
    wait_for(lambda: list(states(run).values()) == ["ready", "ready"])
    a, b = ids
    run.save_review(a, {f"a_{a}_0": "green"})
    assert (b, {"#c": "green"}) in fake.prefilled
    lk = run.slot(b).plan.questions[0].lookup
    assert lk.answer == "green" and lk.auto is True  # given once: trusted from then on
    assert len(answers.list_short()) == 1


def test_closed_tab_marks_error_and_continues(tmp_db):
    ids = seed(tmp_db, 3)
    fake = FakeSession(prefill_fail={1})
    fake.prefill_fail = {ids[0]}
    run = make_run(tmp_db, ids, 1, fake)
    wait_for(lambda: states(run).get(ids[1]) == "ready")
    assert states(run)[ids[0]] == "error" and "tab was closed" in run.slot(ids[0]).error


def test_queue_runs_out_run_ends_ready_stays(tmp_db):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 3, FakeSession())
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    time.sleep(0.1)
    assert run.snapshot()["active"] is True and run.next_ready() == ids[0]
    run.save_review(ids[0], {})
    wait_for(lambda: run.snapshot()["active"] is False)


def test_stop_prepares_nothing_new(tmp_db):
    ids = seed(tmp_db, 3)
    run = make_run(tmp_db, ids, 1, FakeSession())
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.stop()
    run.save_review(ids[0], {})
    time.sleep(0.2)
    assert ids[1] not in states(run) and run.snapshot()["active"] is False


def test_start_while_active_raises(tmp_db):
    ids = seed(tmp_db, 2)
    make_run(tmp_db, ids, 1, FakeSession())
    with pytest.raises(runner.RunBusy):
        runner.start_run(1, lambda ex: None, no_ai, profile=lambda: {}, resume_path=lambda: None)


def test_add_job_joins_active_run(tmp_db):
    ids = seed(tmp_db, 3)
    fake = FakeSession()
    run = make_run(tmp_db, ids[:1], 1, fake)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.add_job(tmp_db.get_job(ids[2]))
    run.save_review(ids[0], {})
    wait_for(lambda: states(run).get(ids[2]) == "ready")


def test_best_queue_excludes_run_and_prep_error(tmp_db):
    from app.main import best_queue
    ids = seed(tmp_db, 3)
    for i in ids:
        tmp_db.update_job(i, fit_score=90)
    tmp_db.update_job(ids[1], prep_error="boom")
    run = make_run(tmp_db, ids[:1], 1, FakeSession())
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    assert [j["id"] for j in best_queue(0)] == [ids[2]]


# ---- final review fixes ----
def test_errored_job_can_be_prepared_again_during_run(tmp_db):
    ids = seed(tmp_db, 2)
    fake = FakeSession()
    fake.prefill_fail = {ids[0]}
    run = make_run(tmp_db, ids, 2, fake)
    wait_for(lambda: states(run).get(ids[0]) == "error" and states(run).get(ids[1]) == "ready")
    fake.prefill_fail = set()
    tmp_db.update_job(ids[0], prep_error=None)
    run.add_job(tmp_db.get_job(ids[0]))
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    assert [s["job_id"] for s in run.snapshot()["slots"]].count(ids[0]) == 1


def test_form_still_looking_up_gets_answer_saved_meanwhile(tmp_db):
    gate, seen, lock = threading.Event(), [], threading.Lock()

    def lookup(label, ftype):
        r = no_ai(label, ftype)  # computed before form 1 is saved...
        with lock:
            seen.append(label)
            second = label == "Favorite color" and seen.count(label) == 2
        if second:
            gate.wait(3)  # ...but returned after
        return r
    ids = seed(tmp_db, 2)
    run = make_run(tmp_db, ids, 2, FakeSession(), lookup=lookup)
    # Both forms look up at nearly the same time, so either can be the one held back: save whichever is ready.
    wait_for(lambda: seen.count("Favorite color") == 2 and "ready" in states(run).values())
    a = next(j for j, st in states(run).items() if st == "ready")
    b = next(j for j in ids if j != a)
    run.save_review(a, {f"a_{a}_0": "green"})
    gate.set()
    wait_for(lambda: states(run).get(b) == "ready")
    assert run.slot(b).plan.questions[0].lookup.answer == "green"
    run.save_review(b, {f"a_{b}_0": "green"})
    assert len(answers.list_short()) == 1


def test_carry_forward_respects_typing_in_other_tab(tmp_db):
    ids = seed(tmp_db, 2)
    fake = FakeSession()
    run = make_run(tmp_db, ids, 2, fake)
    wait_for(lambda: list(states(run).values()) == ["ready", "ready"])
    a, b = ids
    fake.tab.setdefault(b, {})["#c"] = "red"
    run.save_review(a, {f"a_{a}_0": "blue"})
    assert (b, {"#c": "blue"}) not in fake.prefilled and "#c" not in run.slot(b).prefilled


def test_skipped_multiline_writing_prefill_is_cleared(tmp_db):
    db = tmp_db
    db.upsert_job(make_job(external_id="old", company="Globex"))
    old = db.job_id_for("greenhouse:acme", "old")  # written for Globex, so not reused as is for Acme
    answers.record("Why do you want to work here?", "textarea", "Globex: line one\r\nLine two", "new", old)
    ids = seed(tmp_db, 1)
    fake = FakeSession()
    run = make_run(tmp_db, ids, 1, fake)
    j = ids[0]
    wait_for(lambda: states(run).get(j) == "ready")
    fake.tab[j]["#w"] = "Globex: line one\nLine two"  # the DOM normalizes line breaks
    run.save_review(j, {f"skip_{j}_1": "on"})
    assert fake.cleared == [(j, ["#w"])]


def test_closed_tab_on_save_records_nothing(tmp_db):
    answers.record("Favorite color", "text", "blue", "new", None)
    ids = seed(tmp_db, 1)
    fake = FakeSession()
    run = make_run(tmp_db, ids, 1, fake)
    j = ids[0]
    wait_for(lambda: states(run).get(j) == "ready")

    def closed(*a, **k):
        raise RuntimeError(TAB_CLOSED)
    fake.fill_job = closed
    with pytest.raises(RuntimeError):
        run.save_review(j, {f"a_{j}_0": "blue", f"a_{j}_1": "Essay"})
    assert answers.list_short()[0]["confirm_streak"] == 0 and answers.writing_history() == []
    assert states(run)[j] == "error"


def test_second_save_is_refused(tmp_db):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, FakeSession())
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.save_review(ids[0], {f"a_{ids[0]}_0": "blue"})
    with pytest.raises(runner.NotReady):
        run.save_review(ids[0], {f"a_{ids[0]}_0": "blue"})
    assert len(answers.list_short()) == 1


def test_job_waiting_for_a_slot_shows_queued(tmp_db):
    ids = seed(tmp_db, 2)
    run = make_run(tmp_db, ids[:1], 1, FakeSession())
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.add_job(tmp_db.get_job(ids[1]))
    assert run.slot(ids[1]).state == "queued" and states(run)[ids[1]] == "queued"


def test_drop_frees_slot_without_recording(tmp_db):
    answers.record("Favorite color", "text", "blue", "new", None)
    ids = seed(tmp_db, 2)
    run = make_run(tmp_db, ids, 1, FakeSession())
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.drop(ids[0])
    wait_for(lambda: states(run).get(ids[1]) == "ready")
    assert states(run)[ids[0]] == "dropped" and answers.list_short()[0]["confirm_streak"] == 0


def test_worker_survives_queue_error(tmp_db):
    def boom(exclude):
        raise RuntimeError("database is locked")
    runner.close()
    run = runner.start_run(1, boom, no_ai, profile=lambda: {}, resume_path=lambda: None, session=lambda: FakeSession())
    wait_for(lambda: run.snapshot()["notice"] and run.snapshot()["active"] is False)


class ClosedSession(FakeSession):
    """The job's tab loads but shows no form; `closed` says whether its text says the posting is closed."""

    def __init__(self, closed):
        super().__init__()
        self.closed = closed

    def open_job(self, job):
        self.opened.append(job["external_id"])
        return []

    def posting_closed(self, job_id):
        return self.closed


def test_tab_saying_posting_closed_marks_job_closed_and_moves_on(tmp_db):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, ClosedSession(closed=True))
    wait_for(lambda: states(run).get(ids[0]) == "error")
    assert run.slot(ids[0]).error == runner.POSTING_CLOSED
    assert tmp_db.get_job(ids[0])["closed_at"]


def test_tab_with_no_form_and_open_posting_still_asks_for_the_form(tmp_db):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, ClosedSession(closed=False))
    wait_for(lambda: states(run).get(ids[0]) == "error")
    assert run.slot(ids[0]).error == runner.NO_FORM
    assert not tmp_db.get_job(ids[0])["closed_at"]


class BlockedSession(ClosedSession):
    """Tesla: the site shows "Access Denied ... on this server" to the app's browser."""
    def __init__(self):
        super().__init__(closed=False)

    def site_blocked(self, job_id):
        return True


def test_site_that_blocks_the_apps_browser_is_handed_to_you(tmp_db):
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, BlockedSession())
    wait_for(lambda: states(run).get(ids[0]) == "error")
    assert run.slot(ids[0]).error == runner.SITE_BLOCKED
    assert tmp_db.get_job(ids[0])["apply_mode"] == "manual"


def test_block_pages_are_recognized():
    from app.sources.base import says_blocked
    assert says_blocked("Access Denied\nYou don't have permission to access \"http://www.tesla.com/careers\" on this "
                        "server.\nReference #18.6a3c1702.1733690000.1b2c3d4")
    assert says_blocked("Sorry, you have been blocked. You are unable to access example.com")
    assert not says_blocked("Software Engineer Intern. Access to denied parking is limited. Apply now " * 5)
