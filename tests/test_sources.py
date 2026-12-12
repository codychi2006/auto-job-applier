import json
from pathlib import Path

import httpx
import pytest

from app.sources import ats, careers_page, lists
from app.sources.base import PoliteClient

FX = Path(__file__).parent / "fixtures"


def fx(name):
    return (FX / name).read_text()


def client_for(routes: dict, seen=None):
    """routes: substring of URL -> fixture filename."""
    def handler(req):
        if seen is not None:
            seen.append(str(req.url))
        for key, name in routes.items():
            if key in str(req.url):
                ctype = "text/html" if name.endswith(".html") else "application/json"
                return httpx.Response(200, text=fx(name), headers={"content-type": ctype})
        return httpx.Response(404)
    return PoliteClient(transport=httpx.MockTransport(handler), delay=0)


def test_greenhouse():
    jobs = ats.fetch("greenhouse", "acme", client_for({"greenhouse": "greenhouse.json"}))
    j = jobs[0]
    assert (j["title"], j["company"], j["location"]) == ("Software Engineer, New Grad", "Acme", "New York, NY")
    assert j["url"] == "https://boards.greenhouse.io/acme/jobs/4012345"
    assert "Build" in j["description"] and "APIs" in j["description"] and "<" not in j["description"]
    assert jobs[1]["remote"] is True


def test_lever():
    jobs = ats.fetch("lever", "acme", client_for({"lever": "lever.json"}))
    assert jobs[0]["title"] == "Backend Engineer"
    assert jobs[0]["apply_url"] == "https://jobs.lever.co/acme/a1b2c3/apply"
    assert jobs[0]["company"] == "acme"
    assert jobs[1]["remote"] is True


def test_ashby_skips_unlisted():
    jobs = ats.fetch("ashby", "acme", client_for({"ashby": "ashby.json"}))
    assert [j["title"] for j in jobs] == ["ML Engineer"]
    assert jobs[0]["description"] == "Train models."


def test_workable():
    j = ats.fetch("workable", "acme", client_for({"workable": "workable.json"}))[0]
    assert (j["title"], j["company"], j["location"]) == ("QA Engineer", "Acme", "Austin, Texas, United States")


def test_smartrecruiters():
    j = ats.fetch("smartrecruiters", "Acme", client_for({"smartrecruiters": "smartrecruiters.json"}))[0]
    assert j["title"] == "IT Intern" and j["company"] == "Acme Corp"
    assert j["url"] == "https://jobs.smartrecruiters.com/Acme/7440001"


@pytest.mark.parametrize("url,expected", [
    ("https://boards.greenhouse.io/stripe", ("greenhouse", "stripe")),
    ("https://job-boards.greenhouse.io/acme/jobs/123", ("greenhouse", "acme")),
    ("https://jobs.lever.co/palantir/abc", ("lever", "palantir")),
    ("https://jobs.ashbyhq.com/ramp", ("ashby", "ramp")),
    ("https://apply.workable.com/huggingface/", ("workable", "huggingface")),
    ("https://jobs.smartrecruiters.com/Visa", ("smartrecruiters", "Visa")),
    ("https://example.com/careers", None),
])
def test_detect(url, expected):
    assert ats.detect(url) == expected


def test_simplify_active_only_and_fields():
    c = client_for({"Summer2027": "simplify.json", "New-Grad": "simplify.json"})
    out = lists.fetch_simplify(c, "Summer2027-Internships", "simplify_intern")
    assert len(out) == 2
    j = out[1]
    assert j["company"] == "NVIDIA" and j["location"] == "Canada; Santa Clara, CA; United States"
    assert "Summer 2027" in j["description"]


@pytest.mark.parametrize("name,fixture,title", [
    ("remotive", "remotive.json", "Frontend Developer"),
    ("arbeitnow", "arbeitnow.json", "Python Developer"),
    ("remoteok", "remoteok.json", "DevOps Engineer"),
])
def test_boards(name, fixture, title):
    c = client_for({"remotive": "remotive.json", "arbeitnow": "arbeitnow.json", "remoteok": "remoteok.json"})
    jobs = lists.FETCHERS[name](c)
    assert jobs[0]["title"] == title
    assert jobs[0]["description"]


def test_fetch_all_isolates_errors():
    c = client_for({"remotive": "remotive.json"})
    out = lists.fetch_all(c)
    assert isinstance(out["remotive"], list)
    assert isinstance(out["arbeitnow"], Exception)


def test_careers_jsonld_graph():
    c = client_for({"wayne.example": "careers_jsonld.html"})
    jobs = careers_page.fetch("https://wayne.example/careers", c)
    assert len(jobs) == 1
    j = jobs[0]
    assert (j["title"], j["company"], j["location"]) == ("Security Analyst", "Wayne Enterprises", "Gotham, NJ")
    assert j["description"] == "Protect."


def test_careers_page_delegates_to_greenhouse():
    c = client_for({"acme.example": "careers_with_gh_link.html", "boards-api.greenhouse": "greenhouse.json"})
    jobs = careers_page.fetch("https://acme.example/careers", c)
    assert len(jobs) == 2 and jobs[0]["source"] == "greenhouse:acme"


def test_fetch_one_blocked_does_not_fetch():
    seen = []
    c = client_for({}, seen)
    assert careers_page.fetch_one("https://www.linkedin.com/jobs/view/123", c) is None
    assert seen == []


def test_fetch_one_jsonld():
    c = client_for({"wayne.example": "careers_jsonld.html"})
    j = careers_page.fetch_one("https://wayne.example/careers/sa-1", c)
    assert j["title"] == "Security Analyst"


def test_fetch_one_raises_when_page_says_closed():
    from app.sources.base import PostingClosedError

    def handler(req):
        return httpx.Response(200, text="<html><body><h1>Data Intern</h1><p>This job is no longer accepting "
                                         "applications.</p></body></html>", headers={"content-type": "text/html"})
    c = PoliteClient(transport=httpx.MockTransport(handler), delay=0)
    with pytest.raises(PostingClosedError):
        careers_page.fetch_one("https://wayne.example/careers/old-1", c)


def _workday(status, body=None):
    seen = []

    def handler(req):
        seen.append(str(req.url))
        if "/wday/cxs/" in str(req.url):
            return httpx.Response(status, json=body or {})
        return httpx.Response(200, text="<html><body><div id='root'></div></body></html>")
    return PoliteClient(transport=httpx.MockTransport(handler), delay=0), seen


WD = "https://acme.wd5.myworkdayjobs.com/en-US/External/job/Santa-Clara-CA/Software-Intern_R123"


def test_workday_posting_read_from_its_json_and_gone_when_404():
    from app.sources.base import SourceError
    c, seen = _workday(404)
    with pytest.raises(SourceError, match="HTTP 404"):
        careers_page.fetch_one(WD, c)
    assert seen[0] == "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/External/job/Santa-Clara-CA/Software-Intern_R123"


def test_workday_posting_that_cant_be_applied_to_is_closed():
    from app.sources.base import PostingClosedError
    c, _ = _workday(200, {"jobPostingInfo": {"title": "Software Intern", "canApply": False}})
    with pytest.raises(PostingClosedError):
        careers_page.fetch_one(WD, c)


def test_open_workday_posting_is_not_closed():
    c, _ = _workday(200, {"jobPostingInfo": {"title": "Software Intern", "canApply": True}})
    assert careers_page.fetch_one(WD, c) is None


def test_themuse_retired():
    # The Muse shut its public jobs API in Nov 2026 (404 page / Cloudflare 403), so it is no longer fetched.
    asked = []
    c = PoliteClient(transport=httpx.MockTransport(lambda r: asked.append(str(r.url)) or httpx.Response(404)),
                     delay=0)
    out = lists.fetch_all(c)
    assert "themuse" not in out
    assert not any("themuse.com" in u for u in asked)
