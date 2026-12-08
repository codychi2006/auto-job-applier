import json

import pytest
from fastapi.testclient import TestClient

from app import bigco
from tests.conftest import make_job


def add(db, ext, company, status="new"):
    db.upsert_job(make_job(external_id=ext, company=company, title=f"Intern {ext}"))
    jid = db.job_id_for("greenhouse:acme", ext)
    if status != "new":
        db.update_job(jid, status=status)
    return jid


@pytest.fixture
def client(tmp_db):
    from app.main import app
    return TestClient(app)


def test_norm_drops_suffixes_and_punctuation():
    assert bigco.norm("Google, LLC") == "google"
    assert bigco.norm("The Goldman Sachs Group, Inc.") == "goldman sachs"
    assert bigco.norm("JPMorgan Chase & Co.") == "jpmorgan chase"


def test_matches_whole_words_only():
    names = {bigco.norm(n) for n in ["Google", "Amazon", "Apple"]}
    assert bigco.matches("Google LLC", names)
    assert bigco.matches("Amazon Web Services", names)
    assert not bigco.matches("Applebee's", names)
    assert not bigco.matches("Acme", names)
    assert not bigco.matches("", names)


def test_names_default_and_saved(tmp_db):
    assert "Google" in bigco.names() and len(bigco.names()) > 100
    tmp_db.set_setting("big_companies", "Acme\n\n  Initech ")
    assert bigco.names() == ["Acme", "Initech"]


def test_list_jobs_big_only(tmp_db):
    add(tmp_db, "1", "Google LLC")
    add(tmp_db, "2", "Tiny Startup")
    assert [j["company"] for j in tmp_db.list_jobs(big_only=True)] == ["Google LLC"]
    assert len(tmp_db.list_jobs()) == 2


def test_list_jobs_hide_applied(tmp_db):
    for i, st in enumerate(["new", "saved", "ready", "applied", "interviewing", "offer", "rejected"]):
        add(tmp_db, str(i), "Acme", st)
    assert sorted(j["status"] for j in tmp_db.list_jobs(hide_applied=True)) == ["new", "ready", "saved"]
    assert len(tmp_db.list_jobs()) == 7


def test_jobs_page_hides_applied_by_default(client, tmp_db):
    add(tmp_db, "1", "Acme")
    add(tmp_db, "2", "Acme", "applied")
    assert "Intern 1" in client.get("/").text and "Intern 2" not in client.get("/").text
    assert "Intern 2" in client.get("/?status=&show_applied=1").text
    r = client.get("/?status=applied")
    assert "Intern 2" in r.text and "Intern 1" not in r.text


def test_jobs_page_big_filter_is_remembered(client, tmp_db):
    add(tmp_db, "1", "Google")
    add(tmp_db, "2", "Tiny Startup")
    r = client.get("/?status=&big=1")
    assert "Intern 1" in r.text and "Intern 2" not in r.text
    assert json.loads(tmp_db.get_setting("last_filter", "{}"))["big"] is True
    r = client.get("/")  # plain visit reuses the last filter
    assert "Intern 2" not in r.text and 'name="big" value="1" checked' in r.text


def test_profile_saves_big_list_and_empty_restores_default(client, tmp_db):
    assert "Google" in client.get("/profile").text
    client.post("/profile", data={"big_companies": "Acme\nInitech"})
    assert bigco.names() == ["Acme", "Initech"]
    client.post("/profile", data={"big_companies": "  "})
    assert bigco.names() == bigco.DEFAULT


def test_find_jobs_replaced_by_update_postings(client):
    r = client.get("/")
    assert "Find jobs" not in r.text and "Update postings" in r.text
    assert client.post("/find").status_code in (404, 405)


@pytest.mark.parametrize("name", ["Figma", "Stripe", "Ramp", "Scale AI", "Hudson River Trading",
                                  "Jane Street Capital", "Netflix", "Meta", "Anduril Industries", "Notion Labs"])
def test_startups_count_as_big(name):
    assert bigco.matches(name, {bigco.norm(n) for n in bigco.DEFAULT})


@pytest.mark.parametrize("name", ["Mercury Systems", "Cruise Lines", "Acme"])
def test_lookalikes_not_big(name):
    assert not bigco.matches(name, {bigco.norm(n) for n in bigco.DEFAULT})
