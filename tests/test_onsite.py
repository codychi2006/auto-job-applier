from pathlib import Path

from tests.conftest import make_job

FIX = Path(__file__).parent / "fixtures" / "onsite"
LI_URL = "https://www.linkedin.com/jobs/view/123/?trk=abc"
HS_URL = "https://app.joinhandshake.com/stu/jobs/9876"


def _html(name):
    return (FIX / name).read_text()


def test_site_for():
    from app import onsite
    assert onsite.site_for("https://www.linkedin.com/jobs/view/123") == "linkedin"
    assert onsite.site_for("https://app.joinhandshake.com/jobs/9") == "handshake"
    assert onsite.site_for("https://boards.greenhouse.io/x") is None
    assert onsite.site_for("") is None


def test_external_id():
    from app import onsite
    assert onsite.external_id_for("linkedin", LI_URL) == "123"
    assert onsite.external_id_for("linkedin", "https://www.linkedin.com/jobs/search/?currentJobId=456&k=x") == "456"
    assert onsite.external_id_for("handshake", HS_URL) == "9876"


def test_extract_linkedin_without_jsonld():
    from app import onsite
    job = onsite.extract_job(LI_URL, _html("linkedin_job.html"))
    assert job["title"] == "Software Engineer Intern"
    assert job["company"] == "Acme"
    assert job["location"] == "New York, NY"
    assert "Python" in job["description"]
    assert job["source"] == "linkedin" and job["external_id"] == "123"
    assert job["apply_mode"] == "manual"


def test_extract_jsonld():
    from app import onsite
    job = onsite.extract_job(HS_URL, _html("handshake_job.html"))
    assert (job["title"], job["company"], job["location"]) == ("Data Science Intern", "Globex", "Boston, MA")
    assert job["source"] == "handshake" and job["external_id"] == "9876"


def test_extract_blank_returns_none():
    from app import onsite
    assert onsite.extract_job(LI_URL, _html("blank.html")) is None
    assert onsite.extract_job("https://example.com/x", _html("linkedin_job.html")) is None


def test_add_new_then_seen_again_counts_once(tmp_db):
    from app import onsite
    r = onsite.add_job_from_page(LI_URL, _html("linkedin_job.html"))
    assert r.created and not r.already_known and r.job_id
    r2 = onsite.add_job_from_page(LI_URL, _html("linkedin_job.html"))
    assert not r2.created and r2.job_id == r.job_id
    assert onsite.seen_counts()["linkedin"] == {"added": 1, "known": 0}


def test_add_known_from_greenhouse(tmp_db):
    from app import onsite
    from app.sources.base import make_job as mk
    tmp_db.upsert_job(mk(**make_job(title="Software Engineer Intern", location="New York, NY")))
    r = onsite.add_job_from_page(LI_URL, _html("linkedin_job.html"))
    assert r.already_known and not r.created and r.known_source == "greenhouse:acme"
    assert onsite.seen_counts()["linkedin"] == {"added": 0, "known": 1}


def test_known_only_from_other_onsite_site_is_not_known(tmp_db):
    from app import onsite
    html = _html("linkedin_job.html")
    onsite.add_job_from_page("https://app.joinhandshake.com/stu/jobs/55", html)
    r = onsite.add_job_from_page(LI_URL, html)
    assert not r.already_known and not r.created
    assert onsite.seen_counts()["linkedin"] == {"added": 1, "known": 0}


def test_unreadable_page_returns_none(tmp_db):
    from app import onsite
    assert onsite.add_job_from_page(LI_URL, _html("blank.html")) is None
    assert onsite.seen_counts() == {}
