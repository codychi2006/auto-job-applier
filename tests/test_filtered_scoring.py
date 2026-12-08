import re

import pytest
from fastapi.testclient import TestClient

from app import ai
from app.ai_models import BatchItem, BatchScores, ResumeSummary
from tests.conftest import make_job
from tests.fakeai import FakeClient


def smart(kw):
    if kw["output_format"] is ResumeSummary:
        return ResumeSummary(summary="Python dev")
    ids = [int(x) for x in re.findall(r"\[job (\d+)\]", kw["messages"][0]["content"])]
    asked = "interest" in kw["system"][0]["text"].lower()
    return BatchScores(items=[BatchItem(job_id=i, score=70, reason="ok", missing=[],
                                        interest=88 if asked else None,
                                        interest_reason="matches quant" if asked else None) for i in ids])


def batch_prompts(fake):
    return [c["messages"][0]["content"] for c in fake.calls if c["output_format"] is BatchScores]


def add(db, ext, title, **kw):
    db.upsert_job(make_job(external_id=ext, title=title))
    jid = db.job_id_for("greenhouse:acme", ext)
    db.update_job(jid, pre_score=50, **kw)
    return jid


@pytest.fixture
def resume(tmp_db):
    tmp_db.add_resume("r.pdf", "/r", "resume text " * 30)
    return tmp_db.get_resume()


def test_scores_only_filtered_jobs(tmp_db, resume):
    w = [add(tmp_db, f"w{i}", f"Software Intern Winter 2027 #{i}") for i in range(3)]
    s = [add(tmp_db, f"s{i}", f"Software Intern Summer 2027 #{i}") for i in range(3)]
    fake = FakeClient(default=smart)
    ai.score_filtered(["Winter 2027"], [], client=fake)
    ids = {int(x) for p in batch_prompts(fake) for x in re.findall(r"\[job (\d+)\]", p)}
    assert ids == set(w)


def test_allowance_is_cap_minus_already_scored(tmp_db, resume):
    tmp_db.set_setting("score_cap", "5")
    ids = [add(tmp_db, f"{i}", f"Software Intern Winter 2027 #{i}") for i in range(10)]
    for i in ids[:3]:
        tmp_db.update_job(i, fit_score=60, scored_resume_id=resume["id"])
    assert ai.allowance(["Winter 2027"], []) == (2, 3)
    msg = ai.score_filtered(["Winter 2027"], [], client=FakeClient(default=smart))
    assert "Scored 2" in msg
    assert sum(1 for i in ids if tmp_db.get_job(i)["scored_resume_id"] == resume["id"]) == 5


def test_full_filter_makes_no_call(tmp_db, resume):
    tmp_db.set_setting("score_cap", "2")
    ids = [add(tmp_db, f"{i}", f"Software Intern Winter 2027 #{i}") for i in range(4)]
    for i in ids[:2]:
        tmp_db.update_job(i, fit_score=60, scored_resume_id=resume["id"])
    fake = FakeClient(default=smart)
    msg = ai.score_filtered(["Winter 2027"], [], client=fake)
    assert "Already scored 2" in msg and fake.calls == []


def test_old_resume_scores_do_not_count(tmp_db, resume):
    tmp_db.set_setting("score_cap", "2")
    ids = [add(tmp_db, f"{i}", f"Software Intern Winter 2027 #{i}", fit_score=60, scored_resume_id=999)
           for i in range(2)]
    ai.score_filtered(["Winter 2027"], [], client=FakeClient(default=smart))
    assert all(tmp_db.get_job(i)["scored_resume_id"] == resume["id"] for i in ids)


def test_interest_saved_when_text_present(tmp_db, resume):
    tmp_db.set_setting("interest", "quant research")
    j = add(tmp_db, "1", "Quant Intern Winter 2027")
    fake = FakeClient(default=smart)
    ai.score_filtered([], [], client=fake)
    call = [c for c in fake.calls if c["output_format"] is BatchScores][0]
    assert "quant research" in call["system"][1]["text"]
    row = tmp_db.get_job(j)
    assert row["interest_score"] == 88 and row["interest_summary"] == "matches quant"


def test_no_interest_text_no_interest(tmp_db, resume):
    j = add(tmp_db, "1", "Quant Intern Winter 2027")
    fake = FakeClient(default=smart)
    ai.score_filtered([], [], client=fake)
    call = [c for c in fake.calls if c["output_format"] is BatchScores][0]
    assert "interest" not in call["system"][0]["text"].lower()
    assert tmp_db.get_job(j)["interest_score"] is None


def test_changing_interest_clears_scores(tmp_db, resume):
    from app.main import app
    c = TestClient(app)
    j = add(tmp_db, "1", "Intern", fit_score=50, scored_resume_id=resume["id"])
    c.post("/profile", data={"interest": "robotics"})
    assert tmp_db.get_job(j)["scored_resume_id"] is None
    tmp_db.update_job(j, scored_resume_id=resume["id"])
    c.post("/profile", data={"interest": "robotics"})
    assert tmp_db.get_job(j)["scored_resume_id"] == resume["id"]


def test_replace_resume_drops_summary(tmp_db, resume):
    tmp_db.save_feedback("resume_summary", {"summary": "old"}, resume_id=resume["id"])
    tmp_db.replace_resume_file(resume["id"], "new.pdf", "/n", "new text")
    with tmp_db.db() as c:
        assert c.execute("SELECT COUNT(*) FROM feedback WHERE kind='resume_summary'").fetchone()[0] == 0


def test_score_button_posts_filter(tmp_db, monkeypatch):
    from app import main
    seen = []
    monkeypatch.setattr(ai, "score_filtered", lambda terms, cats, **kw: seen.append((terms, cats)) or "ok")
    TestClient(main.app).post("/score-all", data={"term": "Winter 2027", "role": "Software"})
    import time
    end = time.time() + 2
    while not seen and time.time() < end:
        time.sleep(0.02)
    assert seen == [(["Winter 2027"], ["Software"])]


def test_update_scores_only_new_jobs_in_last_filter(tmp_db, resume, monkeypatch):
    import json
    from app import main
    tmp_db.set_setting("last_filter", json.dumps({"terms": ["Winter 2027"], "categories": []}))
    w = add(tmp_db, "w", "Software Intern Winter 2027")
    s = add(tmp_db, "s", "Software Intern Summer 2027")
    seen = []
    monkeypatch.setattr(ai, "score_filtered", lambda terms, cats, ids=None, **kw: seen.append((terms, ids)) or "ok")
    monkeypatch.setattr(main.finder, "run_update", lambda scorer: (scorer([w, s]), {
        "new": 2, "updated": 0, "closed": 0, "reopened": 0, "per_source": {}})[1])
    main._do_update()
    assert seen == [(["Winter 2027"], [w, s])]


def test_empty_interest_renders_dash(tmp_db):
    from app.main import app
    add(tmp_db, "1", "Intern", fit_score=50)
    r = TestClient(app).get("/?status=")
    assert '<td class="score">–</td>' in r.text


def test_clearing_interest_clears_old_interest_scores(tmp_db, resume):
    from app.main import app
    c = TestClient(app)
    tmp_db.set_setting("interest", "quant")
    j = add(tmp_db, "1", "Intern", fit_score=50, interest_score=90, interest_summary="x", scored_resume_id=resume["id"])
    c.post("/profile", data={"interest": ""})
    row = tmp_db.get_job(j)
    assert row["interest_score"] is None and row["interest_summary"] is None


def test_allowance_counts_without_loading_rows(tmp_db, resume, monkeypatch):
    add(tmp_db, "1", "Software Intern Winter 2027", fit_score=50, scored_resume_id=resume["id"])
    add(tmp_db, "2", "Software Intern Winter 2027 b")
    monkeypatch.setattr(tmp_db, "list_jobs", lambda *a, **k: (_ for _ in ()).throw(AssertionError("full fetch")))
    assert ai.allowance(["Winter 2027"], ["Software"]) == (49, 1)


def test_profile_cap_label_describes_filter_total(tmp_db):
    from app.main import app
    r = TestClient(app).get("/profile")
    assert "per filter" in r.text and "per “Find jobs” click" not in r.text


def test_score_more_goes_past_cap(tmp_db, resume):
    tmp_db.set_setting("score_cap", "3")
    ids = [add(tmp_db, f"{i}", f"Software Intern Winter 2027 #{i}") for i in range(10)]
    for i in ids[:3]:
        tmp_db.update_job(i, fit_score=60, scored_resume_id=resume["id"])
    msg = ai.score_filtered(["Winter 2027"], [], client=FakeClient(default=smart), extra=True)
    assert "Scored 3 more" in msg
    assert sum(1 for i in ids if tmp_db.get_job(i)["scored_resume_id"] == resume["id"]) == 6


def test_score_more_nothing_left_no_call(tmp_db, resume):
    j = add(tmp_db, "1", "Software Intern Winter 2027", fit_score=60, scored_resume_id=resume["id"])
    fake = FakeClient(default=smart)
    msg = ai.score_filtered(["Winter 2027"], [], client=fake, extra=True)
    assert "Nothing left to score" in msg and fake.calls == []


def test_score_more_cap_zero(tmp_db, resume):
    tmp_db.set_setting("score_cap", "0")
    add(tmp_db, "1", "Software Intern Winter 2027")
    fake = FakeClient(default=smart)
    msg = ai.score_filtered(["Winter 2027"], [], client=fake, extra=True)
    assert "cap is 0" in msg and fake.calls == []


def test_score_more_route_passes_extra(tmp_db, monkeypatch):
    import time
    from app import main
    seen = []
    monkeypatch.setattr(ai, "score_filtered", lambda t, c, **kw: seen.append((t, c, kw.get("extra"))) or "ok")
    TestClient(main.app).post("/score-more", data={"term": "Winter 2027"})
    end = time.time() + 2
    while not seen and time.time() < end:
        time.sleep(0.02)
    assert seen == [(["Winter 2027"], [], True)]


def test_job_list_shows_score_another_button(tmp_db, resume):
    from app.main import app
    tmp_db.set_setting("score_cap", "30")
    add(tmp_db, "1", "Software Intern Winter 2027")
    assert "Score another 30" in TestClient(app).get("/?status=").text


def test_normal_path_cap_zero_message(tmp_db, resume):
    tmp_db.set_setting("score_cap", "0")
    add(tmp_db, "1", "Software Intern Winter 2027")
    msg = ai.score_filtered(["Winter 2027"], [], client=FakeClient(default=smart))
    assert "cap is 0" in msg and "Score another" not in msg
