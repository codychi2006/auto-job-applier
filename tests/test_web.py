import pytest
from fastapi.testclient import TestClient

from tests.conftest import make_job


@pytest.fixture
def client(tmp_db):
    from app.main import app
    return TestClient(app)


def test_home_renders_empty(client):
    r = client.get("/")
    assert r.status_code == 200 and "Find jobs" in r.text


def test_home_lists_jobs(client, tmp_db):
    tmp_db.upsert_job(make_job(title="Data Engineer Intern"))
    assert "Data Engineer Intern" in client.get("/").text


def test_job_page_and_status(client, tmp_db):
    tmp_db.upsert_job(make_job())
    jid = tmp_db.list_jobs()[0]["id"]
    assert client.get(f"/jobs/{jid}").status_code == 200
    client.post(f"/jobs/{jid}/status", data={"status": "saved"})
    assert tmp_db.get_job(jid)["status"] == "saved"


def test_paste_blocked_requires_description(client, tmp_db):
    r = client.post("/paste", data={"url": "https://www.linkedin.com/jobs/view/1", "description": ""})
    assert r.status_code == 400
    r = client.post("/paste", data={"url": "https://www.linkedin.com/jobs/view/1", "title": "SWE",
                                    "company": "Acme", "description": "Build stuff"}, follow_redirects=False)
    assert r.status_code == 303
    job = tmp_db.list_jobs()[0]
    assert job["apply_mode"] == "manual" and job["source"] == "pasted"


def test_profile_saves_score_cap(client, tmp_db):
    client.post("/profile", data={"first_name": "Jordan", "score_cap": "25"})
    assert tmp_db.get_setting("score_cap", "50") == "25"
    assert tmp_db.get_profile()["first_name"] == "Jordan"


def test_profile_rejects_bad_score_cap(client, tmp_db):
    r = client.post("/profile", data={"score_cap": "lots"})
    assert r.status_code == 400 and tmp_db.get_setting("score_cap", "50") == "50"


def test_questions_page_lists_writing_history(client, tmp_db):
    from app import answers
    answers.record("Why do you want to work here?", "textarea", "Mission fit", "new", job_id=1)
    r = client.get("/questions")
    assert "Why do you want to work here?" in r.text and "Mission fit" in r.text


def test_companies_add_detects_ats(client, tmp_db):
    client.post("/companies", data={"url": "https://boards.greenhouse.io/stripe", "name": ""})
    co = tmp_db.list_companies()[0]
    assert (co["ats"], co["ats_token"], co["name"]) == ("greenhouse", "stripe", "stripe")


def test_library_crud(client, tmp_db):
    client.post("/library", data={"kind": "project", "title": "Rideshare app", "org": "Hackathon",
                                  "bullets": "Built it", "skills": "Flutter"})
    exp = tmp_db.list_experiences()[0]
    assert exp["title"] == "Rideshare app" and exp["on_resume"] == 0
    client.post(f"/library/{exp['id']}/delete")
    assert tmp_db.list_experiences() == []


def test_resume_upload_rejects_scan(client, tmp_path):
    from tests.pdfgen import make_pdf
    p = tmp_path / "scan.pdf"
    make_pdf(p, [])
    r = client.post("/resumes", files={"file": ("scan.pdf", p.read_bytes(), "application/pdf")})
    assert r.status_code == 400 and "scanned PDF" in r.text


class FakeSession:
    def __init__(self, plan):
        self.plan, self.filled = plan, []

    def open_job(self, job):
        return [q.field for q in self.plan.questions]

    def fill_job(self, job_id, plan, answers, resume_path, cover=None, drafted=None):
        self.filled.append((job_id, answers, drafted))


def _plan():
    from app.filler import Field, FillPlan, PlanQuestion
    fields = [Field("#q2", "Are you legally authorized to work in the United States?", "select", True, ["Yes", "No"]),
              Field("#q3", "Why do you want to work at Acme?", "textarea", True, [])]
    return FillPlan(known={"#first_name": "Jordan"}, known_fields=[Field("#first_name", "First Name", "text")],
                    questions=[PlanQuestion(f, None) for f in fields], resume_selector="#resume")


def _no_ai(monkeypatch):
    from app import answers, main
    monkeypatch.setattr(main, "_lookup", lambda l, t: answers.lookup(l, t, matcher=lambda a, b: None,
                                                                     classifier=answers.rule_kind))


def test_prepare_then_apply_records_answers(client, tmp_db, monkeypatch):
    from app import answers, filler
    _no_ai(monkeypatch)
    tmp_db.upsert_job(make_job())
    jid = tmp_db.list_jobs()[0]["id"]
    fake = FakeSession(_plan())
    monkeypatch.setattr(filler, "session", lambda: fake)
    r = client.post(f"/jobs/{jid}/prepare")
    assert "authorized to work" in r.text and "Draft with Claude" in r.text
    r = client.post("/apply", data={"job_ids": str(jid), f"a_{jid}_0": "Yes", f"a_{jid}_1": "I like rockets",
                                    f"drafted_{jid}_1": "1"})
    assert r.status_code == 200 and "I submitted it" in r.text
    assert fake.filled[0][1] == {"#q2": "Yes", "#q3": "I like rockets"} and fake.filled[0][2] == {"#q3"}
    assert len(answers.list_short()) == 1 and len(answers.writing_history()) == 1
    assert tmp_db.get_job(jid)["status"] == "ready"


def test_fourth_time_short_answer_is_automatic(client, tmp_db, monkeypatch):
    from app import filler
    _no_ai(monkeypatch)
    tmp_db.upsert_job(make_job())
    jid = tmp_db.list_jobs()[0]["id"]
    for _ in range(4):  # 1 new + 3 confirms
        fake = FakeSession(_plan())
        monkeypatch.setattr(filler, "session", lambda: fake)
        client.post(f"/jobs/{jid}/prepare")
        client.post("/apply", data={"job_ids": str(jid), f"a_{jid}_0": "Yes"})
    fake = FakeSession(_plan())
    monkeypatch.setattr(filler, "session", lambda: fake)
    assert "Auto: Yes" in client.post(f"/jobs/{jid}/prepare").text


def test_render_job_with_feedback(client, tmp_db):
    tmp_db.upsert_job(make_job())
    jid = tmp_db.list_jobs()[0]["id"]
    tmp_db.save_feedback("resume_feedback", {"summary": "Lead with impact", "cut": [{"bullet": "Old", "reason": "r"}],
                                             "replace": [], "add": [{"experience_id": None, "text": "Add X",
                                                                     "where": "Projects", "reason": "r"}],
                                             "grow": [{"action": "Build a REST API", "why": "w", "effort": "days"}]},
                         job_id=jid)
    tmp_db.save_feedback("cover_letter", {"text": "Dear team"}, job_id=jid)
    t = client.get(f"/jobs/{jid}").text
    assert "Lead with impact" in t and "Build a REST API" in t and "Dear team" in t


def test_render_other_pages(client):
    for path in ("/profile", "/library", "/resumes", "/companies", "/questions"):
        assert client.get(path).status_code == 200, path


def test_profile_saves_parallel_lookups(client, tmp_db):
    client.post("/profile", data={"parallel_lookups": "4"})
    assert tmp_db.get_setting("parallel_lookups", "3") == "4"
    for bad in ("x", "0", "6"):
        r = client.post("/profile", data={"parallel_lookups": bad})
        assert r.status_code == 400 and tmp_db.get_setting("parallel_lookups", "3") == "4"
