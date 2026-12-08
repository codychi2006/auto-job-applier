"""Jobs page: every matching job is reachable, and top companies / new postings come first among ties."""
import pytest
from fastapi.testclient import TestClient

from tests.conftest import make_job


def _add(db, n, **kw):
    db.upsert_job(make_job(external_id=str(n), url=f"https://boards.greenhouse.io/x/jobs/{n}",
                           title=kw.pop("title", f"Engineer {n}"), **kw))
    return db.job_id_for("greenhouse:acme", str(n))


def _companies(db, **kw):
    return [r["company"] for r in db.list_jobs(**kw)]


# ---- order ----
def test_big_company_first_among_ties(tmp_db):
    _add(tmp_db, 1, company="Netflix")
    _add(tmp_db, 2, company="Acme")  # inserted later: today it would come first
    assert _companies(tmp_db) == ["Netflix", "Acme"]


def test_newer_posting_first_among_ties(tmp_db):
    _add(tmp_db, 1, company="Older", posted_at="2026-10-01")
    _add(tmp_db, 2, company="Newer", posted_at="2026-12-01")
    _add(tmp_db, 3, company="Undated")
    assert _companies(tmp_db) == ["Newer", "Older", "Undated"]


def test_fit_still_wins(tmp_db):
    _add(tmp_db, 1, company="Netflix")
    acme = _add(tmp_db, 2, company="Acme")
    tmp_db.update_job(acme, fit_score=80)
    assert _companies(tmp_db) == ["Acme", "Netflix"]


def test_interest_sort_still_first(tmp_db):
    _add(tmp_db, 1, company="Netflix")
    acme = _add(tmp_db, 2, company="Acme")
    tmp_db.update_job(acme, interest_score=90)
    assert _companies(tmp_db, sort="interest") == ["Acme", "Netflix"]


# ---- offset and count ----
def test_offset_and_count(tmp_db):
    for n in range(5):
        _add(tmp_db, n)
    assert tmp_db.count_jobs() == 5
    assert len(tmp_db.list_jobs(limit=2, offset=4)) == 1


def test_count_matches_filters(tmp_db):
    _add(tmp_db, 1, company="Netflix", title="Software Engineer Intern - Summer 2027")
    _add(tmp_db, 2, company="Acme", title="Software Engineer Intern - Summer 2027")
    _add(tmp_db, 3, company="Meta", title="Software Engineer Intern - Fall 2027")
    for kw in ({"big_only": True}, {"terms": ["Summer 2027"]}, {"big_only": True, "terms": ["Summer 2027"]},
               {"q": "Meta"}):
        assert tmp_db.count_jobs(**kw) == len(tmp_db.list_jobs(limit=100000, **kw)), kw
    assert tmp_db.count_jobs(big_only=True, terms=["Summer 2027"]) == 1


# ---- the Jobs page ----
@pytest.fixture
def client(tmp_db, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "PAGE_SIZE", 2)
    return TestClient(main.app)


def _five(db):
    for n in range(5):
        _add(db, n, title=f"Role{n} Intern - Summer 2027", posted_at=f"2026-12-0{n + 1}")


def test_page_shows_count(client, tmp_db):
    _five(tmp_db)
    r = client.get("/?status=")
    assert "Showing 1–2 of 5" in r.text and "Role4" in r.text and "Role0" not in r.text


def test_next_page(client, tmp_db):
    _five(tmp_db)
    r = client.get("/?status=&page=3")
    assert "Showing 5–5 of 5" in r.text and "Role0" in r.text and "Role4" not in r.text


@pytest.mark.parametrize("page,shown", [("0", "1–2"), ("-1", "1–2"), ("abc", "1–2"), ("99", "5–5")])
def test_bad_page_clamps(client, tmp_db, page, shown):
    _five(tmp_db)
    assert f"Showing {shown} of 5" in client.get(f"/?status=&page={page}").text


def test_pager_keeps_filters(client, tmp_db):
    _five(tmp_db)
    r = client.get("/?term=Summer 2027&page=1")
    assert "Showing 1–2 of 5" in r.text
    assert 'href="/?term=Summer+2027&amp;page=2"' in r.text


def test_page_only_keeps_saved_filter(client, tmp_db):
    _five(tmp_db)
    _add(tmp_db, 9, company="Netflix", title="SWE Intern - Summer 2027")
    client.get("/?big=1")  # saves the filter
    r = client.get("/?page=1")
    assert "Showing 1–1 of 1" in r.text and "Netflix" in r.text


def test_empty_shows_zero(client, tmp_db):
    r = client.get("/?status=")
    assert r.status_code == 200 and "Showing 0 jobs" in r.text and "page=2" not in r.text
