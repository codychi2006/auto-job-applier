"""Blind Rate writing page and the writing-grader judge check."""
import pytest
from fastapi.testclient import TestClient

from app import answers
from tests.conftest import make_job


def job(db, n):
    db.upsert_job(make_job(external_id=str(n), title=f"Job {n}", company=f"Co{n}"))
    return db.job_id_for("greenhouse:acme", str(n))


def seed_pieces(db):
    a, b = job(db, 1), job(db, 2)
    db.save_feedback("cover_letter", {"text": "old letter"}, job_id=a)
    db.save_feedback("cover_letter", {"text": "Dear Co1, edited letter"}, job_id=a)
    db.save_feedback("cover_letter", {"text": "Dear Co2"}, job_id=b)
    answers.record("Why do you want to work here?", "textarea", "Because of the mission.", "new", job_id=a)
    answers.record("What is your phone?", "tel", "555", "new", job_id=a)  # short: never a writing piece
    return a, b


def test_pick_copies_cover_letters_and_written_answers_once(tmp_db):
    a, b = seed_pieces(tmp_db)
    assert tmp_db.pick_eval_writing(20) == 3
    rows = tmp_db.eval_writing_rows()
    got = {(r["kind"], r["job_id"], r["question"], r["text"]) for r in rows}
    assert ("cover_letter", a, "Cover letter", "Dear Co1, edited letter") in got
    assert ("cover_letter", b, "Cover letter", "Dear Co2") in got
    assert ("answer", a, "Why do you want to work here?", "Because of the mission.") in got
    assert all(r["title"] and r["company"] for r in rows)
    assert tmp_db.pick_eval_writing(20) == 0  # no repeats


def test_pick_respects_n_and_grades_validate(tmp_db):
    seed_pieces(tmp_db)
    assert tmp_db.pick_eval_writing(2) == 2
    rid = tmp_db.eval_writing_rows()[0]["id"]
    with pytest.raises(ValueError):
        tmp_db.set_writing_label(rid, "A+")
    tmp_db.set_writing_label(rid, "B")
    assert [r["label"] for r in tmp_db.eval_writing_labeled()] == ["B"]


@pytest.fixture
def client(tmp_db):
    from app.main import app
    return TestClient(app)


def test_rate_writing_page_is_blind(client, tmp_db):
    seed_pieces(tmp_db)
    r = client.get("/eval/writing")
    assert r.status_code == 200 and "Pick 20 pieces" in r.text
    client.post("/eval/writing/pick", data={"n": "20"})
    first = tmp_db.eval_writing_rows()[0]
    r = client.get("/eval/writing")
    assert first["text"] in r.text and "0 of 3 graded" in r.text
    assert "Grade it" not in r.text and "gradeIt" not in r.text
    client.post(f"/eval/writing/{first['id']}", data={"grade": "C"})
    r = client.get("/eval/writing")
    assert "1 of 3 graded" in r.text
    assert client.post(f"/eval/writing/{first['id']}", data={"grade": "Z"}).status_code == 400


def test_rate_writing_empty_state_explains(client):
    client.post("/eval/writing/pick", data={"n": "20"})
    assert "cover letters" in client.get("/eval/writing").text


def test_profile_links_to_rate_writing(client):
    assert "/eval/writing" in client.get("/profile").text
