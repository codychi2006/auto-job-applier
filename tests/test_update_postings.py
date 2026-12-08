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


# ---- final review fixes ----
def test_partial_feeds_never_close(tmp_db):
    for src in ("themuse", "arbeitnow", "remoteok", "remotive", "smartrecruiters:acme", "careers:jobs.acme.com"):
        tmp_db.upsert_job(job("old", title=f"Old {src}", source=src, url=f"https://x.test/{src}/old"))
    groups = {src: [job("new", title=f"New {src}", source=src, url=f"https://x.test/{src}/new")]
              for src in ("themuse", "arbeitnow", "remoteok", "remotive", "smartrecruiters:acme", "careers:jobs.acme.com")}
    rep = run(groups)
    assert rep["closed"] == 0
    with tmp_db.db() as c:
        assert c.execute("SELECT COUNT(*) FROM jobs WHERE closed_at IS NOT NULL").fetchone()[0] == 0


def test_two_groups_same_source_do_not_close_each_other(tmp_db):
    tmp_db.upsert_job(job("1"))
    tmp_db.upsert_job(job("2", title="Data Intern"))
    rep = run({"acmeA": [job("1")], "acmeB": [job("2", title="Data Intern")]})
    assert rep["closed"] == 0 and not tmp_db.get_job(jid(tmp_db, "1"))["closed_at"]


def test_failed_group_protects_shared_source(tmp_db):
    tmp_db.upsert_job(job("1"))
    tmp_db.upsert_job(job("2", title="Data Intern"))
    tmp_db.add_company("Acme", "https://boards.greenhouse.io/acme", "greenhouse", "acme")
    rep = finder.run_update(client=object(), list_fetcher=lambda c: {"x": [job("1")]},
                            company_fetcher=lambda u, c: (_ for _ in ()).throw(SourceError("boards down")),
                            page_fetcher=lambda u, c: None)
    assert not tmp_db.get_job(jid(tmp_db, "2"))["closed_at"]


def test_job_listed_under_another_source_stays_open(tmp_db):
    url = "https://boards.greenhouse.io/acme/jobs/9"
    tmp_db.upsert_job(job("s9", title="Hardware Intern", source="simplify_intern", url=url))
    rep = run({"simplify_intern": [job("other", title="Other Intern", source="simplify_intern",
                                       url="https://x.test/o")],
               "acme": [job("9", title="Hardware Intern", url=url)]})
    assert not tmp_db.get_job(jid(tmp_db, "s9", "simplify_intern"))["closed_at"]


def test_failed_list_source_rows_not_reread(tmp_db):
    for i in range(5):
        tmp_db.upsert_job(job(f"s{i}", title=f"Intern {i}", source="simplify_intern", url=f"https://x.test/{i}"))
    fetched = []
    run({"simplify_intern": SourceError("down")}, page_fetcher=lambda u, c: fetched.append(u))
    assert fetched == []


def test_pasted_reread_ignores_a_different_job(tmp_db):
    tmp_db.upsert_job(job("p1", title="Robotics Intern", source="pasted", url="https://example.com/jobs/1"))
    other = job("zz", title="Totally Different Job", desc="Other text", url="https://example.com/jobs/77")
    run({}, page_fetcher=lambda u, c: other)
    row = tmp_db.get_job(jid(tmp_db, "p1", "pasted"))
    assert row["title"] == "Robotics Intern"


def test_uncovered_ats_board_fetched_once_and_closes_missing(tmp_db, monkeypatch):
    from app.sources import ats
    tmp_db.upsert_job(job("1", source="greenhouse:beta", url="https://boards.greenhouse.io/beta/jobs/1"))
    tmp_db.upsert_job(job("2", title="Data Intern", source="greenhouse:beta",
                          url="https://boards.greenhouse.io/beta/jobs/2"))
    calls = []

    def board(a, token, c):
        calls.append((a, token))
        return [job("1", source="greenhouse:beta", url="https://boards.greenhouse.io/beta/jobs/1")]
    monkeypatch.setattr(ats, "fetch", board)
    run({}, page_fetcher=lambda u, c: (_ for _ in ()).throw(AssertionError("per-job fetch")))
    assert calls == [("greenhouse", "beta")]
    assert tmp_db.get_job(jid(tmp_db, "2", "greenhouse:beta"))["closed_at"]
    assert not tmp_db.get_job(jid(tmp_db, "1", "greenhouse:beta"))["closed_at"]


def test_pasted_job_whose_page_says_closed_is_closed(tmp_db):
    from app.sources.base import PostingClosedError
    tmp_db.upsert_job(job("p1", source="pasted", url="https://example.com/jobs/1"))

    def page(url, c):
        raise PostingClosedError("example.com: posting says it's no longer accepting applications")
    counts = run({}, page_fetcher=page)
    assert tmp_db.get_job(jid(tmp_db, "p1", "pasted"))["closed_at"]
    assert counts["closed"] == 1
