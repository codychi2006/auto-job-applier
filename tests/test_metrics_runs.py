from app import metrics, runner


def runs(db):
    with db.db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM app_runs ORDER BY id")]


def clock(monkeypatch, t):
    monkeypatch.setattr(metrics, "_now", lambda: t[0])


def test_run_row_lifecycle(tmp_db, monkeypatch):
    t = [1000.0]
    clock(monkeypatch, t)
    slot = runner.Slot(11, "Engineer", "Acme")  # opens
    slot.state = "looking up"
    t[0] = 1010.0
    slot.state = "ready"
    t[0] = 1100.0
    slot.state = "filling"        # 90 s on Review
    slot.state = "next page"
    t[0] = 1200.0
    slot.state = "ready"
    t[0] = 1230.0
    slot.state = "filling"        # 30 s more
    slot.page = 2
    slot.auto_pages = [1]
    slot.submitted = True
    slot.state = "done"
    got = runs(tmp_db)
    assert len(got) == 1
    r = got[0]
    assert r["job_id"] == 11 and r["outcome"] == "submitted_by_app"
    assert r["review_s"] == 120 and r["pages"] == 2 and r["auto_pages"] == 1
    assert r["ready_at"] and r["finished_at"]


def test_done_without_submit_is_ready_for_you(tmp_db):
    slot = runner.Slot(12, "Engineer", "Acme")
    slot.state = "done"
    assert runs(tmp_db)[0]["outcome"] == "ready_for_you"


def test_failed_then_continued_same_row(tmp_db):
    slot = runner.Slot(13, "Engineer", "Acme")
    slot.state = "error"
    assert runs(tmp_db)[0]["outcome"] == "failed"
    slot.state = "opening"  # Continue
    assert runs(tmp_db)[0]["outcome"] is None and runs(tmp_db)[0]["finished_at"] is None
    slot.state = "done"
    got = runs(tmp_db)
    assert len(got) == 1 and got[0]["outcome"] == "ready_for_you"


def test_new_slot_for_same_job_after_failure_reuses_row(tmp_db):
    runner.Slot(14, "Engineer", "Acme").state = "manual"
    runner.Slot(14, "Engineer", "Acme").state = "done"  # Try again makes a fresh slot
    got = runs(tmp_db)
    assert len(got) == 1 and got[0]["outcome"] == "ready_for_you"


def test_queued_slot_not_counted_yet(tmp_db):
    runner.Slot(15, "Engineer", "Acme", state="queued")
    assert runs(tmp_db) == []


def test_slot_without_database_is_fine():
    runner.Slot(16, "Engineer", "Acme").state = "done"  # no tables: nothing raised


def test_spawn_tags_job(tmp_db):
    run = runner.Run(1, lambda: None, None, {}, lambda: None)
    try:
        slot = runner.Slot(17, "Engineer", "Acme", state="queued")
        assert run._spawn(slot, metrics.current_job).result(timeout=5) == 17
    finally:
        run.close()
