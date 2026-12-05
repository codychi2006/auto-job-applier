from app import prescore
from tests.conftest import make_job

LIB = [{"skills": "Python, SQL, React", "bullets": "Built dashboards"}]
RESUME = "Experience with Python, Docker and AWS. Built REST APIs."


def test_skill_terms_from_library_and_resume():
    terms = prescore.skill_terms(RESUME, LIB)
    assert {"python", "sql", "react", "docker", "aws"} <= terms


def test_pre_score_ranks_matching_job_higher():
    terms = prescore.skill_terms(RESUME, LIB)
    good = {"title": "Backend Engineer", "description": "Requirements: Python, SQL, Docker, AWS"}
    bad = {"title": "Backend Engineer", "description": "Requirements: Java, Kotlin, Spring, Oracle"}
    assert prescore.pre_score(good, terms, []) > prescore.pre_score(bad, terms, [])
    assert 0 <= prescore.pre_score(bad, terms, []) <= 100


def test_pre_score_title_keywords():
    s1 = prescore.pre_score({"title": "Data Analyst", "description": ""}, set(), ["data"])
    s2 = prescore.pre_score({"title": "Nurse", "description": ""}, set(), ["data"])
    assert s1 > s2


def test_pre_score_empty_library_uses_keywords():
    assert prescore.pre_score({"title": "Engineer", "description": "Python"}, set(), []) >= 0


def test_skill_match_is_whole_word():
    terms = {"go"}
    assert prescore.pre_score({"title": "x", "description": "Requirements: Go, Rust"}, terms, []) > \
        prescore.pre_score({"title": "x", "description": "Requirements: good communication, Rust"}, terms, [])


def test_rescore_all_updates_rows(tmp_db):
    tmp_db.add_resume("r.pdf", "/r", RESUME)
    tmp_db.save_profile({"keywords": "engineer"})
    tmp_db.upsert_job(make_job(external_id="1", title="Software Engineer", description="Python Docker AWS"))
    tmp_db.upsert_job(make_job(external_id="2", title="Chef", description="Knife skills"))
    assert prescore.rescore_all() == 2
    rows = {r["external_id"]: r["pre_score"] for r in tmp_db.list_jobs()}
    assert rows["1"] > rows["2"]


def test_jobs_list_orders_by_prescore_when_unscored(tmp_db):
    tmp_db.upsert_job(make_job(external_id="1", title="A"))
    tmp_db.upsert_job(make_job(external_id="2", title="B"))
    tmp_db.update_job(tmp_db.job_id_for("greenhouse:acme", "2"), pre_score=80)
    tmp_db.update_job(tmp_db.job_id_for("greenhouse:acme", "1"), pre_score=10)
    assert [j["external_id"] for j in tmp_db.list_jobs()] == ["2", "1"]


def test_migration_adds_pre_score_to_old_db(tmp_path, monkeypatch):
    import sqlite3
    monkeypatch.setenv("JOBAPP_DATA_DIR", str(tmp_path))
    con = sqlite3.connect(tmp_path / "jobs.db")
    con.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY, source TEXT NOT NULL, external_id TEXT NOT NULL, "
                "title TEXT NOT NULL, UNIQUE(source, external_id))")
    con.commit(); con.close()
    from app import db
    db.init_db()
    with db.db() as c:
        assert "pre_score" in {r["name"] for r in c.execute("PRAGMA table_info(jobs)")}


def test_run_find_prescores_before_scoring(tmp_db):
    from app import finder
    from app.sources.base import make_job as mj
    seen = []

    def scorer(ids):
        seen.append(tmp_db.get_job(ids[0])["pre_score"])
    finder.run_find(client=object(), list_fetcher=lambda c: {"s": [mj(source="s", external_id="1", title="Eng",
                                                                          company="A", description="Python")]},
                    company_fetcher=lambda u, c: [], scorer=scorer)
    assert seen and seen[0] is not None


def test_jobs_page_shows_prescore(tmp_db):
    from fastapi.testclient import TestClient
    from app.main import app
    tmp_db.upsert_job(make_job())
    tmp_db.update_job(tmp_db.list_jobs()[0]["id"], pre_score=64)
    assert "~64" in TestClient(app).get("/").text
