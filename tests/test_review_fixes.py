"""Tests for findings from the final code review."""
import shutil
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import ai, filler
from app.ai_models import FitScore
from app.sources import base
from tests.conftest import make_job
from tests.fakeai import FakeClient

FORMS = Path(__file__).parent / "fixtures" / "forms"
EXE = shutil.which("google-chrome") or shutil.which("chromium")


# 1. Draft button markup
def test_draft_button_attribute_is_well_formed(tmp_db, monkeypatch):
    from tests.test_web import FakeSession, _no_ai, _plan
    from app.main import app
    _no_ai(monkeypatch)
    tmp_db.upsert_job(make_job())
    jid = tmp_db.list_jobs()[0]["id"]
    monkeypatch.setattr(filler, "session", lambda: FakeSession(_plan()))
    html = TestClient(app).post(f"/jobs/{jid}/prepare").text
    assert "onclick='draftIt(" in html
    assert 'onclick="draftIt(' not in html


# 2. Browser worker recovery
def test_launch_failure_raises_promptly():
    def bad_launch(p, profile_dir):
        raise RuntimeError("no browser")
    s = filler.BrowserSession(launcher=bad_launch)
    with pytest.raises(RuntimeError, match="no browser"):
        s.call(lambda ctx: 1, timeout=10)


@pytest.mark.skipif(not EXE, reason="needs Chrome")
def test_relaunches_after_window_closed(tmp_path):
    def launch(p, profile_dir):
        return p.chromium.launch_persistent_context(str(tmp_path / "prof"), headless=True, executable_path=EXE)
    s = filler.BrowserSession(launcher=launch)
    job = {"id": 1, "url": (FORMS / "greenhouse.html").as_uri(), "apply_url": None, "apply_mode": "auto"}
    assert len(s.open_job(job)) > 3
    s.call(lambda ctx: ctx.close())
    assert len(s.open_job(job)) > 3
    s.close()


def test_lookup_survives_any_ai_failure(tmp_db, monkeypatch):
    from app import answers, main

    def boom(*a, **k):
        raise ConnectionError("no network")
    monkeypatch.setattr(ai, "classify_question", boom)
    r = main._lookup("Why do you want to work here?", "textarea")
    assert r.kind == "writing" and r.question_id is None


def test_quick_batch_continues_after_one_job_fails(tmp_db, monkeypatch):
    from tests.test_web import FakeSession, _no_ai, _plan
    from app.main import app
    _no_ai(monkeypatch)
    for ext in ("a", "b"):
        tmp_db.upsert_job(make_job(external_id=ext, title=f"Job {ext}", url=f"https://jobs.lever.co/x/{ext}"))
        tmp_db.update_job(tmp_db.job_id_for("greenhouse:acme", ext), fit_score=90 if ext == "a" else 80)

    class S(FakeSession):
        def open_job(self, job):
            if job["external_id"] == "a":
                raise TimeoutError("page took too long")
            return super().open_job(job)
    monkeypatch.setattr(filler, "session", lambda: S(_plan()))
    r = TestClient(app).post("/quick/next", data={"min_score": "50", "batch": "2"})
    assert r.status_code == 200
    assert "Job b" in r.text and "page took too long" in r.text


# 3. Redirects to blocked domains
def test_redirect_to_blocked_domain_refused():
    seen = []

    def handler(req):
        seen.append(req.url.host)
        if req.url.host == "short.test":
            return httpx.Response(302, headers={"location": "https://www.linkedin.com/jobs/view/9"})
        return httpx.Response(200, text="should not get here")
    c = base.PoliteClient(transport=httpx.MockTransport(handler), delay=0)
    with pytest.raises(base.BlockedDomainError):
        c.get_text("https://short.test/x")
    assert "www.linkedin.com" not in seen


# 4. Cross-source dedup with real-world field differences
def test_dedup_simplify_vs_greenhouse_by_url(tmp_db):
    from app.sources.base import make_job as mj
    gh = mj(source="greenhouse:acme", external_id="4012345", title="Software Engineer Intern", company="Acme",
            location="New York, NY", url="https://boards.greenhouse.io/acme/jobs/4012345")
    sim = mj(source="simplify_intern", external_id="uuid", title="Software Engineer Intern - Summer 2027",
             company="Acme Corp", location="New York, NY; Remote",
             url="https://boards.greenhouse.io/acme/jobs/4012345/?utm_source=Simplify&ref=Simplify")
    assert tmp_db.upsert_job(gh) is True
    assert tmp_db.upsert_job(sim) is False


# 5. Scoring keeps going after an error
def test_scoring_continues_after_error(tmp_db):
    for i in range(3):
        tmp_db.upsert_job(make_job(external_id=str(i)))
    tmp_db.add_resume("r.pdf", "/r.pdf", "resume")
    ids = [r["id"] for r in tmp_db.list_jobs()]
    outs = [lambda kw: (_ for _ in ()).throw(ai.AIError("overloaded")),
            FitScore(score=60, reason="ok", missing=[]), FitScore(score=70, reason="ok", missing=[])]
    fake = FakeClient(outputs=outs)
    assert ai.score_new_jobs(ids, client=fake) == 2


# 6. Forms embedded in an iframe
@pytest.mark.skipif(not EXE, reason="needs Chrome")
def test_scan_finds_form_inside_iframe():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, executable_path=EXE)
        page = b.new_page()
        page.goto((FORMS / "iframe_host.html").as_uri())
        page.wait_for_timeout(300)
        fields = filler.scan_form_anywhere(page)
        assert any("First Name" in f.label for f in fields)
        assert page.url.endswith("greenhouse.html")
        b.close()


# 7. Unlabelled fields never use answer memory
def test_unlabelled_fields_skip_memory():
    called = []
    f = filler.Field("input[name=\"x[0]\"]", "x[0]", "text", False, [], labelled=False)
    plan = filler.plan_fill([f], {}, lookup=lambda l, t: called.append(l))
    assert called == [] and plan.questions[0].lookup.question_id is None and plan.questions[0].no_memory
