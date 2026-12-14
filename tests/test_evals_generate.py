"""Practice pieces for Rate writing: cover letters and answers written on purpose at A to F quality."""
from collections import Counter

import pytest
from fastapi.testclient import TestClient

from app import ai
from app.ai_models import CoverLetter
from app.evals import EvalError, generate, writing
from tests.conftest import make_job
from tests.fakeai import FakeClient


def seed(db, n=6):
    for i in range(n):
        db.upsert_job(make_job(external_id=str(i), title=f"Job {i}", company=f"Co{i}", description=f"Requirements: {i}"))
    db.add_resume("r.pdf", "/r", "Casey Rivera\nPython, SQL. Built a Flask app.")
    db.save_profile({"first_name": "Casey", "last_name": "Rivera"})


def echo(kw):
    return CoverLetter(text="piece by [name]: " + kw["system"][0]["text"][:40])


def test_generates_a_spread_of_levels_with_level_hidden_on_the_page(tmp_db):
    seed(tmp_db)
    fake = FakeClient(default=echo)
    assert generate.generate_writing(10, client=fake) == 10
    rows = tmp_db.eval_writing_rows()
    assert len(rows) == 10 and Counter(r["target"] for r in rows) == Counter("ABCDF" * 2)
    assert {r["kind"] for r in rows} == {"cover_letter", "answer"}
    assert all(r["question"] in generate.QUESTIONS or r["question"] == "Cover letter" for r in rows)
    assert len({(r["job_id"], r["question"]) for r in rows}) == 10
    assert all(c["model"] == ai.writing_model() for c in fake.calls)
    assert all("Casey Rivera" in r["text"] for r in rows)  # [name] put back
    asked = [c["system"][0]["text"] for c in fake.calls]
    assert all("never invent" in a.lower() for a in asked)
    assert any("level A" in a for a in asked) and any("level F" in a for a in asked)


def test_generating_again_adds_new_pieces_only(tmp_db):
    seed(tmp_db, 3)
    generate.generate_writing(6, client=FakeClient(default=echo))
    generate.generate_writing(6, client=FakeClient(default=echo))
    rows = tmp_db.eval_writing_rows()
    assert len({(r["job_id"], r["question"]) for r in rows}) == len(rows) == 12


def test_a_failed_piece_is_skipped(tmp_db):
    seed(tmp_db)
    assert generate.generate_writing(3, client=FakeClient(outputs=[None], default=echo)) == 2


def test_needs_a_resume_and_jobs(tmp_db):
    with pytest.raises(EvalError, match="resume"):
        generate.generate_writing(5, client=FakeClient(default=echo))


def test_report_metrics_compare_with_intended_level():
    rows = [{"label": "A", "grade": "B", "target": "A"}, {"label": "C", "grade": "C", "target": "D"},
            {"label": "B", "grade": "B", "target": None}]
    m = writing.writing_metrics(rows)
    assert m["with_target"] == 2 and m["claude_hits_target"] == 0 and m["you_hit_target"] == 0.5


@pytest.fixture
def client(tmp_db):
    from app.main import app
    return TestClient(app)


def test_page_offers_generate_and_never_shows_the_level(client, tmp_db, monkeypatch):
    seed(tmp_db)
    r = client.get("/eval/writing")
    assert "Generate 20 practice pieces" in r.text
    generate.generate_writing(5, client=FakeClient(default=lambda kw: CoverLetter(text="Plain text body.")))
    r = client.get("/eval/writing")
    assert "Plain text body." in r.text and "target" not in r.text.lower()
    called = {}
    monkeypatch.setattr(generate, "generate_writing", lambda n: called.setdefault("n", n) or n)
    client.post("/eval/writing/generate", data={"n": "20"})
    import time
    for _ in range(50):
        if called:
            break
        time.sleep(0.02)
    assert called == {"n": 20}
