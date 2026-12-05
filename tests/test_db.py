from tests.conftest import make_job


def test_upsert_dedups_by_source_id(tmp_db):
    assert tmp_db.upsert_job(make_job()) is True
    assert tmp_db.upsert_job(make_job()) is False
    assert len(tmp_db.list_jobs()) == 1


def test_upsert_dedups_by_fingerprint(tmp_db):
    assert tmp_db.upsert_job(make_job(fingerprint="abc")) is True
    assert tmp_db.upsert_job(make_job(source="simplify_intern", external_id="x9", fingerprint="abc")) is False
    assert len(tmp_db.list_jobs()) == 1


def test_settings_default_and_set(tmp_db):
    assert tmp_db.get_setting("score_cap", "50") == "50"
    tmp_db.set_setting("score_cap", "20")
    assert tmp_db.get_setting("score_cap", "50") == "20"


def test_default_resume_switch(tmp_db):
    a = tmp_db.add_resume("a.pdf", "/a.pdf", "text a")
    b = tmp_db.add_resume("b.pdf", "/b.pdf", "text b")
    assert tmp_db.get_resume()["id"] == a
    tmp_db.set_default_resume(b)
    assert tmp_db.get_resume()["id"] == b


def test_questions_table_exists(tmp_db):
    with tmp_db.db() as c:
        cols = {r["name"] for r in c.execute("PRAGMA table_info(questions)")}
    assert {"norm_text", "kind", "answer", "confirm_streak", "auto"} <= cols
