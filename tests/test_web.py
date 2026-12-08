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

    def prefill_job(self, job_id, plan, values, resume_path):
        self.prefilled = getattr(self, "prefilled", []) + [(job_id, dict(values))]

    def read_job(self, job_id, fields):
        return {}

    def clear_job(self, job_id, fields):
        pass


def wait_review(client, jid, marker="Save and fill", timeout=3.0):
    import time
    end = time.time() + timeout
    while time.time() < end:
        r = client.get(f"/review/{jid}")
        if marker in r.text:
            return r
        time.sleep(0.05)
    raise AssertionError(r.text[:500])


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


def test_prepare_then_review_records_answers(client, tmp_db, monkeypatch):
    from app import answers, filler
    _no_ai(monkeypatch)
    tmp_db.upsert_job(make_job())
    jid = tmp_db.list_jobs()[0]["id"]
    fake = FakeSession(_plan())
    monkeypatch.setattr(filler, "session", lambda: fake)
    r = client.post(f"/jobs/{jid}/prepare", follow_redirects=False)
    assert r.headers["location"] == f"/review/{jid}"
    r = wait_review(client, jid)
    assert "authorized to work" in r.text and "Draft with Claude" in r.text
    r = client.post(f"/review/{jid}", data={f"a_{jid}_0": "Yes", f"a_{jid}_1": "I like rockets",
                                            f"drafted_{jid}_1": "1"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/review"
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
        wait_review(client, jid)
        client.post(f"/review/{jid}", data={f"a_{jid}_0": "Yes"})
    fake = FakeSession(_plan())
    monkeypatch.setattr(filler, "session", lambda: fake)
    client.post(f"/jobs/{jid}/prepare")
    assert "Auto: Yes" in wait_review(client, jid).text


def test_review_page_lists_states_and_later(client, tmp_db, monkeypatch):
    from app import filler
    _no_ai(monkeypatch)
    tmp_db.upsert_job(make_job(external_id="1", title="Rocket Engineer"))
    tmp_db.upsert_job(make_job(external_id="2", title="Broken Job"))
    bad = tmp_db.job_id_for("greenhouse:acme", "2")
    tmp_db.update_job(bad, prep_error="page didn't load")
    jid = tmp_db.job_id_for("greenhouse:acme", "1")
    monkeypatch.setattr(filler, "session", lambda: FakeSession(_plan()))
    client.post(f"/jobs/{jid}/prepare")
    wait_review(client, jid)
    r = client.get("/review")
    assert "Rocket Engineer" in r.text and "ready" in r.text and f"/review/{jid}" in r.text
    assert "For later" in r.text and "Broken Job" in r.text and "page didn&#39;t load" in r.text


def test_review_save_goes_to_next_ready(client, tmp_db, monkeypatch):
    from app import filler, main
    _no_ai(monkeypatch)
    for e in ("a", "b"):
        tmp_db.upsert_job(make_job(external_id=e, title=f"Job {e}"))
        tmp_db.update_job(tmp_db.job_id_for("greenhouse:acme", e), fit_score=90)
    a, b = (tmp_db.job_id_for("greenhouse:acme", e) for e in ("a", "b"))
    monkeypatch.setattr(filler, "session", lambda: FakeSession(_plan()))
    client.post("/quick/start", data={"min_score": "50", "batch": "2"})
    wait_review(client, a)
    wait_review(client, b)
    r = client.post(f"/review/{a}", data={}, follow_redirects=False)
    assert r.headers["location"] == f"/review/{b}"


def test_start_while_active_redirects_with_message(client, tmp_db, monkeypatch):
    from app import filler
    _no_ai(monkeypatch)
    for e in ("a", "b"):
        tmp_db.upsert_job(make_job(external_id=e))
        tmp_db.update_job(tmp_db.job_id_for("greenhouse:acme", e), fit_score=90)
    monkeypatch.setattr(filler, "session", lambda: FakeSession(_plan()))
    client.post("/quick/start", data={"min_score": "50", "batch": "1"})
    r = client.post("/quick/start", data={"min_score": "50", "batch": "1"})
    assert "already going" in r.text


def test_retry_clears_prep_error(client, tmp_db):
    tmp_db.upsert_job(make_job())
    jid = tmp_db.list_jobs()[0]["id"]
    tmp_db.update_job(jid, prep_error="boom")
    client.post(f"/later/{jid}/retry")
    assert tmp_db.get_job(jid)["prep_error"] is None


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


def test_drop_form_from_review(client, tmp_db, monkeypatch):
    from app import filler, runner
    _no_ai(monkeypatch)
    tmp_db.upsert_job(make_job())
    jid = tmp_db.list_jobs()[0]["id"]
    monkeypatch.setattr(filler, "session", lambda: FakeSession(_plan()))
    client.post(f"/jobs/{jid}/prepare")
    assert "Drop this form" in wait_review(client, jid).text
    r = client.post(f"/review/{jid}/drop", follow_redirects=False)
    assert r.headers["location"] == "/review" and runner.current().slot(jid).state == "dropped"
    assert client.post(f"/review/{jid}", data={}).status_code == 409


def test_jobs_page_shows_onsite_counts(client, tmp_db):
    with tmp_db.db() as c:
        c.execute("INSERT INTO onsite_seen(site, external_id, job_id, already_known, seen_at) VALUES('linkedin','1',1,1,'t')")
        c.execute("INSERT INTO onsite_seen(site, external_id, job_id, already_known, seen_at) VALUES('linkedin','2',2,0,'t')")
    r = client.get("/")
    assert "LinkedIn: 1 new, 1 already known" in r.text
    assert "Open LinkedIn" in r.text


def test_open_site_calls_session(client, monkeypatch):
    from app import filler
    seen = []

    class Fake:
        def open_site(self, url):
            seen.append(url)
    monkeypatch.setattr(filler, "session", lambda: Fake())
    r = client.post("/browser/open?site=linkedin", follow_redirects=False)
    assert r.status_code == 303 and seen == ["https://www.linkedin.com/jobs/"]
    client.post("/browser/open?site=handshake", follow_redirects=False)
    assert seen[-1] == "https://app.joinhandshake.com/stu/postings"


def test_open_site_rejects_unknown(client):
    assert client.post("/browser/open?site=evil", follow_redirects=False).status_code == 400


def test_review_shows_sections_and_extras(client, tmp_db):
    from app.sections import SectionReport
    from tests.test_runner import COLOR, FakeSession, make_run, seed, states, wait_for
    pid = tmp_db.save_experience({"kind": "project", "title": "Job bot", "org": "", "start": "", "end": "",
                                  "bullets": "", "skills": "", "on_resume": 1})
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, FakeSession(fields=[COLOR]))
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.slot(ids[0]).sections = SectionReport(kinds=["education", "work"], filled=["B.S. Computer Science, SBU"],
                                              fixed=["Software Eng. Intern, Acme"], unmatched=["Barista, Cafe"])
    html = wait_review(client, ids[0]).text
    assert "Education" in html and "B.S. Computer Science, SBU" in html
    assert "Software Eng. Intern, Acme" in html and "fixed" in html.lower()
    assert "On the form but not in your library" in html and "Barista, Cafe" in html
    assert f'name="extra_{pid}"' in html and "Job bot" in html
    box = html[html.index(f'name="extra_{pid}"') - 80: html.index(f'name="extra_{pid}"') + 80]
    assert "checked" not in box


def test_review_hides_sections_when_page_has_none(client, tmp_db):
    from tests.test_runner import COLOR, FakeSession, make_run, seed, states, wait_for
    tmp_db.save_experience({"kind": "project", "title": "Job bot", "org": "", "start": "", "end": "",
                            "bullets": "", "skills": "", "on_resume": 1})
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, FakeSession(fields=[COLOR]))
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    assert "extra_" not in wait_review(client, ids[0]).text


def test_review_lists_fields_already_filled_on_site(client, tmp_db):
    from app.filler import Field
    from tests.test_runner import COLOR, FakeSession, make_run, seed, states, wait_for
    done = Field("#cn", "Country", "listbox", value="United States of America")
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, FakeSession(fields=[COLOR, done]))
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    html = wait_review(client, ids[0]).text
    assert "Already filled on the site" in html and "United States of America" in html
    assert [q.field.label for q in run.slot(ids[0]).plan.questions] == [COLOR.label]


def test_review_shows_skills_added_and_missing(client, tmp_db):
    from app.sections import SectionReport
    from tests.test_runner import COLOR, FakeSession, make_run, seed, states, wait_for
    ids = seed(tmp_db, 1)
    run = make_run(tmp_db, ids, 1, FakeSession(fields=[COLOR]))
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    run.slot(ids[0]).sections = SectionReport(kinds=["skills"], skills_added=["Java", "SQL"], skills_missing=["Rust"])
    html = wait_review(client, ids[0]).text
    assert "Skills added: Java, SQL" in html and "Rust" in html


def test_review_checkbox_group_and_date_questions(client, tmp_db, monkeypatch):
    from app import answers, filler
    from app.filler import Field, FillPlan, PlanQuestion
    _no_ai(monkeypatch)
    tmp_db.upsert_job(make_job())
    jid = tmp_db.list_jobs()[0]["id"]
    fields = [Field("#reloc", "Are you interested in relocating? If so, where?", "checkbox_group", True,
                    ["Atlanta, GA", "Seattle, WA", "Remote"]),
              Field("#d", "When are you available to start?", "date_parts", True, parts="DMY")]
    fake = FakeSession(FillPlan(questions=[PlanQuestion(f, None) for f in fields]))
    monkeypatch.setattr(filler, "session", lambda: fake)
    client.post(f"/jobs/{jid}/prepare")
    r = wait_review(client, jid)
    assert r.text.count(f'type="checkbox" name="a_{jid}_0"') == 3 and f'type="date" name="a_{jid}_1"' in r.text
    client.post(f"/review/{jid}", data={f"a_{jid}_0": ["Atlanta, GA", "Remote"], f"a_{jid}_1": "2027-05-15"})
    assert fake.filled[0][1] == {"#reloc": "Atlanta, GA; Remote", "#d": "2027-05-15"}
    saved = {q["text"]: q["answer"] for q in answers.list_short()}
    assert saved["Are you interested in relocating? If so, where?"] == "Atlanta, GA; Remote"


def test_profile_lists_everything_learned(client, tmp_db):
    from app import answers, rules
    answers.read_field("Pls specify", "text", interpreter=lambda *a: ("What is your preferred name?", "short"))
    qid = answers.record("Are you authorized to work in the US?", "select", "Yes", "new", job_id=1)
    answers.lookup("Do you have the right to work here?", "select", matcher=lambda t, c: qid,
                   classifier=answers.rule_kind)
    rules.remembering(lambda q, a, o: "3.75 - 4.00")("GPA", "3.85", ["Below 3.75", "3.75 - 4.00"])
    rules.mark_read("jobs.x.com", "abc")
    text = client.get("/profile").text
    assert "What the app has learned" in text
    for want in ("What is your preferred name?", "Do you have the right to work here?", "3.75 - 4.00", "jobs.x.com"):
        assert want in text
    m = rules.choice_matches()[0]
    client.post("/learned/forget-choice", data={"norm_answer": m["norm_answer"], "options_sig": m["options_sig"],
                                                 "strict": str(m["strict"])})
    client.post("/learned/forget-match", data={"norm_text": answers.question_matches()[0]["norm_text"]})
    client.post("/learned/forget-reading", data={"norm_raw": answers.readings()[0]["norm_raw"]})
    assert "Pages Claude has read" in text and "Pages already checked" not in text
    client.post("/learned/forget-read", data={"host": "jobs.x.com"})
    assert rules.choice_matches() == [] and answers.question_matches() == [] and answers.readings() == []
    assert rules.read_pages() == [] and not rules.read_page_known("jobs.x.com", "abc")


def test_profile_lists_field_fixes_with_forget(client, tmp_db):
    from app import fieldfix
    fieldfix.save_fix("jobs.x.com", "Start date", "text", {"fix": "format", "pattern": "MM/YYYY", "text": ""})
    text = client.get("/profile").text
    assert "How it fills odd fields" in text and "MM/YYYY" in text
    row = fieldfix.field_fixes()[0]
    client.post("/learned/forget-fix", data={"host": row["host"], "label_norm": row["label_norm"],
                                            "field_type": row["field_type"]})
    assert fieldfix.field_fixes() == []


def test_auto_submit_switch(client, tmp_db):
    assert 'name="auto_submit"' in client.get("/profile").text and tmp_db.get_setting("auto_submit", "1") == "1"
    client.post("/profile", data={"auto_submit_shown": "1"})
    assert tmp_db.get_setting("auto_submit", "1") == "0"
    client.post("/profile", data={"auto_submit_shown": "1", "auto_submit": "1"})
    assert tmp_db.get_setting("auto_submit", "1") == "1"
    client.post("/profile", data={"first_name": "Sam"})  # a form without the switch leaves it alone
    assert tmp_db.get_setting("auto_submit", "1") == "1"


def test_fix_a_rule_with_claude(client, tmp_db, monkeypatch):
    from app import ai, ai_models, fieldfix
    fieldfix.save_fix("jobs.x.com", "Skills", "text", {"fix": "type_enter", "pattern": "", "text": ""})
    assert "Fix with Claude" in client.get("/profile").text
    monkeypatch.setattr(ai, "fix_rule", lambda model, rule, note, context="": ai_models.FieldFix(fix="type_keys"))
    row = fieldfix.field_fixes()[0]
    r = client.post("/learned/fix", data={"kind": "fieldfix", "host": row["host"], "label_norm": row["label_norm"],
                                          "field_type": row["field_type"], "note": "Enter skips every other skill"})
    assert r.status_code == 200 and "now uses" in r.text
    assert fieldfix.field_fixes()[0]["fix"]["fix"] == "type_keys"
    assert "fixed by you" in r.text and "Enter skips every other skill" in r.text


def test_fix_a_rule_refused_shows_why(client, tmp_db, monkeypatch):
    from app import ai, ai_models
    tmp_db.save_page_pattern("jobs.x.com", "fp1", "gate", "click", "Next", "Gate")
    monkeypatch.setattr(ai, "fix_rule", lambda model, rule, note, context="": ai_models.PageSteps(
        steps=[ai_models.PageStep(do="click", target="Submit")], note=""))
    r = client.post("/learned/fix", data={"kind": "page", "host": "jobs.x.com", "fingerprint": "fp1", "note": "x"})
    assert "only you submit" in r.text and tmp_db.page_pattern("jobs.x.com", "fp1")["action"] == "click"


def test_fix_a_rule_when_claude_is_unavailable(client, tmp_db, monkeypatch):
    from app import ai, fieldfix
    fieldfix.save_fix("jobs.x.com", "Skills", "text", {"fix": "type_enter", "pattern": "", "text": ""})

    def down(*a, **k):
        raise ai.AIStop("Out of credit.")
    monkeypatch.setattr(ai, "fix_rule", down)
    row = fieldfix.field_fixes()[0]
    r = client.post("/learned/fix", data={"kind": "fieldfix", "host": row["host"], "label_norm": row["label_norm"],
                                          "field_type": row["field_type"], "note": "x"})
    assert "Out of credit." in r.text and fieldfix.field_fixes()[0]["fix"]["fix"] == "type_enter"
