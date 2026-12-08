import json

import pytest
from fastapi.testclient import TestClient

from tests.conftest import make_job


def add(db, ext, title, **kw):
    db.upsert_job(make_job(external_id=ext, title=title))
    jid = db.job_id_for("greenhouse:acme", ext)
    if kw:
        db.update_job(jid, **kw)
    return jid


@pytest.fixture
def client(tmp_db):
    from app.main import app
    return TestClient(app)


def test_season_filter_includes_unlabelled_internships(tmp_db):
    w = add(tmp_db, "1", "Software Intern - Winter 2027")
    u = add(tmp_db, "2", "Software Engineer Intern")
    add(tmp_db, "3", "Software Engineer")
    add(tmp_db, "4", "Software Intern - Summer 2027")
    assert {j["id"] for j in tmp_db.list_jobs(terms=["Winter 2027"])} == {w, u}


def test_role_filter(tmp_db):
    a = add(tmp_db, "1", "Machine Learning Intern")
    add(tmp_db, "2", "Backend Developer")
    assert [j["id"] for j in tmp_db.list_jobs(categories=["AI/ML/Data"])] == [a]


def test_sort_by_interest(tmp_db):
    a = add(tmp_db, "1", "A", fit_score=90, interest_score=10)
    b = add(tmp_db, "2", "B", fit_score=50, interest_score=95)
    assert [j["id"] for j in tmp_db.list_jobs(sort="interest")] == [b, a]
    assert [j["id"] for j in tmp_db.list_jobs()] == [a, b]


def test_term_options_order(tmp_db):
    for i, t in enumerate(["Fall 2026", "Winter 2027", "Summer 2027", "Winter 2028"]):
        add(tmp_db, str(i), f"Intern {t}")
    assert tmp_db.term_options() == ["Winter 2028", "Summer 2027", "Winter 2027", "Fall 2026"]


def test_job_list_page_filters_and_saves_last(client, tmp_db):
    add(tmp_db, "1", "Software Intern - Winter 2027")
    add(tmp_db, "2", "Hardware Intern - Winter 2027")
    add(tmp_db, "3", "Software Intern - Summer 2027")
    r = client.get("/", params=[("term", "Winter 2027"), ("role", "Software")])
    assert "Software Intern - Winter 2027" in r.text
    assert "Hardware Intern - Winter 2027" not in r.text and "Software Intern - Summer 2027" not in r.text
    assert json.loads(tmp_db.get_setting("last_filter", "{}")) == {"terms": ["Winter 2027"], "categories": ["Software"], "big": False}
