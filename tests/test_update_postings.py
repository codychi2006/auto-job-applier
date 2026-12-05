import pytest
from fastapi.testclient import TestClient

from app import finder
from app.sources.base import SourceError, make_job as mj


def job(ext, title="Software Intern", desc="Build things.", source="greenhouse:acme", url=None, **kw):
    return mj(source=source, external_id=ext, title=title, company="Acme", location="NY",
              url=url or f"https://boards.greenhouse.io/acme/jobs/{ext}", description=desc, **kw)


def run(groups, page_fetcher=lambda url, c: None):
    return finder.run_update(client=object(), list_fetcher=lambda c: groups, company_fetcher=lambda u, c: [],
                             page_fetcher=page_fetcher)


def jid(db, ext, source="greenhouse:acme"):
    return db.job_id_for(source, ext)


def test_changed_posting_updates_and_clears_score(tmp_db):
    tmp_db.upsert_job(job("1"))
    tmp_db.update_job(jid(tmp_db, "1"), fit_score=70, scored_resume_id=5)
    rep = run({"acme": [job("1", title="Software Intern - Winter 2027", desc="New requirements.")]})
    row = tmp_db.get_job(jid(tmp_db, "1"))
    assert row["title"] == "Software Intern - Winter 2027" and row["description"] == "New requirements."
    assert row["term"] == "Winter 2027" and row["scored_resume_id"] is None and rep["updated"] == 1


def test_same_posting_keeps_score(tmp_db):
    tmp_db.upsert_job(job("1"))
    tmp_db.update_job(jid(tmp_db, "1"), scored_resume_id=5)
    run({"acme": [job("1")]})
    assert tmp_db.get_job(jid(tmp_db, "1"))["scored_resume_id"] == 5


def test_missing_posting_closes(tmp_db):
    tmp_db.upsert_job(job("1"))
    tmp_db.upsert_job(job("2", title="Data Intern"))
    rep = run({"acme": [job("1")]})
    assert tmp_db.get_job(jid(tmp_db, "2"))["closed_at"] and not tmp_db.get_job(jid(tmp_db, "1"))["closed_at"]
    assert rep["closed"] == 1


def test_failed_source_closes_nothing(tmp_db):
    tmp_db.upsert_job(job("1"))
    run({"acme": SourceError("boards.greenhouse.io: HTTP 500")})
    assert not tmp_db.get_job(jid(tmp_db, "1"))["closed_at"]


def test_empty_group_closes_nothing(tmp_db):
    tmp_db.upsert_job(job("1"))
    run({"acme": []})
    assert not tmp_db.get_job(jid(tmp_db, "1"))["closed_at"]


def test_closed_job_reopens(tmp_db):
    tmp_db.upsert_job(job("1"))
    tmp_db.update_job(jid(tmp_db, "1"), closed_at="2026-12-01")
    rep = run({"acme": [job("1")]})
    assert tmp_db.get_job(jid(tmp_db, "1"))["closed_at"] is None and rep["reopened"] == 1


def test_closed_hidden_but_applied_shown(tmp_db):
    tmp_db.upsert_job(job("1"))
    tmp_db.upsert_job(job("2", title="Data Intern"))
    tmp_db.update_job(jid(tmp_db, "1"), closed_at="x")
    tmp_db.update_job(jid(tmp_db, "2"), closed_at="x", status="applied")
    assert [j["id"] for j in tmp_db.list_jobs()] == [jid(tmp_db, "2")]
    assert len(tmp_db.list_jobs(show_closed=True)) == 2


def test_closed_skipped_by_scoring_and_quick_queue(tmp_db):
    from app import ai
    from app.main import quick_queue
    tmp_db.upsert_job(job("1"))
    tmp_db.update_job(jid(tmp_db, "1"), closed_at="x", fit_score=90)
    assert ai.matching_jobs([], []) == [] and tmp_db.count_filtered() == 0 and quick_queue(0) == []


def test_uncovered_pasted_job_404_closes_and_blocked_not_fetched(tmp_db):
    tmp_db.upsert_job(job("p1", source="pasted", url="https://example.com/jobs/1"))
    tmp_db.upsert_job(job("p2", title="Data Intern", source="pasted", url="https://www.linkedin.com/jobs/view/2"))
    tmp_db.upsert_job(job("p3", title="Hardware Intern", source="pasted", url="https://example.com/jobs/3"))
    fetched = []

    def page(url, c):
        fetched.append(url)
        if url.endswith("/1"):
            raise SourceError("example.com: HTTP 404")
        raise SourceError("example.com: HTTP 503")
    run({}, page_fetcher=page)
    assert "https://www.linkedin.com/jobs/view/2" not in fetched
    assert tmp_db.get_job(jid(tmp_db, "p1", "pasted"))["closed_at"]
    assert not tmp_db.get_job(jid(tmp_db, "p3", "pasted"))["closed_at"]


def test_update_button_route(tmp_db, monkeypatch):
    import time
    from app import main
    calls = []
    monkeypatch.setattr(main.finder, "run_update",
                        lambda scorer=None: calls.append(1) or {"updated": 1, "closed": 2, "reopened": 0, "new": 3,
                                                                 "per_source": {}})
    TestClient(main.app).post("/update")
    end = time.time() + 2
    while main.TASKS.get("update", {}).get("running", True) and time.time() < end:
        time.sleep(0.02)
    assert calls and "closed 2" in main.TASKS["update"]["message"]


def test_find_unchanged_does_not_update_existing(tmp_db):
    tmp_db.upsert_job(job("1"))
    tmp_db.upsert_job(job("2", title="Data Intern"))
    finder.run_find(client=object(), list_fetcher=lambda c: {"acme": [job("1", title="Changed")]},
                    company_fetcher=lambda u, c: [])
    assert tmp_db.get_job(jid(tmp_db, "1"))["title"] == "Software Intern"
    assert not tmp_db.get_job(jid(tmp_db, "2"))["closed_at"]


def test_list_page_show_closed_and_badge(tmp_db):
    from app.main import app
    tmp_db.upsert_job(job("1", title="Old Intern"))
    tmp_db.update_job(jid(tmp_db, "1"), closed_at="2026-12-05")
    c = TestClient(app)
    assert "Old Intern" not in c.get("/?status=").text
    r = c.get("/?status=&show_closed=1")
    assert "Old Intern" in r.text and "Closed" in r.text and "Update postings" in r.text
    assert "Posting closed" in c.get(f"/jobs/{jid(tmp_db, '1')}").text
