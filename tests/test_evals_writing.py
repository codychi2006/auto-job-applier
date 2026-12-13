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


# ---- the judge check: Claude's grade vs C's ----
from app import ai  # noqa: E402
from app.ai_models import AnswerGrade  # noqa: E402
from app.evals import EvalError, writing  # noqa: E402
from tests.fakeai import FakeClient  # noqa: E402


def rows(pairs):
    return [{"label": you, "grade": claude} for you, claude in pairs]


def test_metrics_report_direction_not_just_agreement():
    m = writing.writing_metrics(rows([("A", "B"), ("B", "C"), ("C", "D"), ("B", "C")]))
    assert m["n"] == 4 and m["graded"] == 4 and m["exact"] == 0 and m["within_one"] == 1
    assert m["mean_gap"] == -1 and m["stricter"] == 4 and m["same"] == 0 and m["looser"] == 0
    assert m["spearman"] == 1.0
    assert m["grid"]["B"]["C"] == 2 and m["grid"]["A"]["B"] == 1


def test_metrics_mixed_and_failures():
    m = writing.writing_metrics(rows([("A", "A"), ("C", "A"), ("D", "F"), ("B", None)]))
    assert m["graded"] == 3 and m["failures"] == 1 and abs(m["exact"] - 1 / 3) < 1e-9
    assert m["stricter"] == 1 and m["looser"] == 1 and m["same"] == 1 and m["mean_gap"] == round((0 + 2 - 1) / 3, 2)
    assert writing.writing_metrics([])["mean_gap"] is None


def grade(g):
    return AnswerGrade(grade=g, works="w", fixes=["a", "b", "c", "d"], flags=[])


def test_run_writing_grades_rated_pieces_with_the_real_grader(tmp_db):
    seed_pieces(tmp_db)
    tmp_db.pick_eval_writing(20)
    pieces = tmp_db.eval_writing_rows()
    for p, g in zip(pieces, ["A", "B", "C"]):
        tmp_db.set_writing_label(p["id"], g)
    fake = FakeClient(outputs=[grade("B"), None, grade("D")])
    run = writing.run_writing(client=fake)
    assert all(c["model"] == ai.writing_model() for c in fake.calls) and len(fake.calls) == 3
    assert pieces[0]["text"] in fake.calls[0]["messages"][0]["content"]
    assert [r["grade"] for r in run["rows"]] == ["B", None, "D"] and run["rows"][1]["error"]
    assert run["metrics"]["graded"] == 2 and run["metrics"]["stricter"] == 2
    assert len(run["prompt"]) == 12 and run["usage"]["calls"] == 3


def test_run_writing_without_grades_explains(tmp_db):
    with pytest.raises(EvalError, match="Rate writing"):
        writing.run_writing(client=FakeClient())
