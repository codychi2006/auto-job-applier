import httpx
import pytest

from app.sources import base


def test_fingerprint_normalizes():
    assert base.fingerprint("Stripe, Inc.", "Software Engineer ", "NYC") == \
        base.fingerprint("stripe", "software  engineer", "nyc")


def test_fingerprint_differs_by_title():
    assert base.fingerprint("Acme", "SWE", "NYC") != base.fingerprint("Acme", "PM", "NYC")


def test_is_blocked():
    assert base.is_blocked("https://www.linkedin.com/jobs/view/1")
    assert base.is_blocked("https://app.joinhandshake.com/jobs/2")
    assert not base.is_blocked("https://boards.greenhouse.io/x")


def test_is_blocked_does_not_match_lookalike():
    assert not base.is_blocked("https://mylinkedin.company.com/jobs")


def test_html_to_text_unescapes():
    assert base.html_to_text("&lt;p&gt;Hi&lt;/p&gt;") == "Hi"
    assert base.html_to_text("<ul><li>A</li><li>B</li></ul>").split() == ["A", "B"]


def _client(handler, **kw):
    return base.PoliteClient(transport=httpx.MockTransport(handler), **kw)


def test_get_json_ok():
    c = _client(lambda r: httpx.Response(200, json={"a": 1}))
    assert c.get_json("https://x.test/a") == {"a": 1}


def test_get_json_bad_status_raises():
    c = _client(lambda r: httpx.Response(500, text="boom"))
    with pytest.raises(base.SourceError):
        c.get_json("https://x.test/a")


def test_get_json_html_raises():
    c = _client(lambda r: httpx.Response(200, text="<html>nope</html>"))
    with pytest.raises(base.SourceError):
        c.get_json("https://x.test/a")


def test_blocked_url_not_requested():
    seen = []
    c = _client(lambda r: seen.append(r) or httpx.Response(200, text="x"))
    with pytest.raises(base.BlockedDomainError):
        c.get_text("https://www.indeed.com/viewjob?jk=1")
    assert seen == []


def test_polite_delay_same_host(monkeypatch):
    sleeps = []
    clock = iter([0.0, 0.2, 0.2])
    c = _client(lambda r: httpx.Response(200, json={}), delay=1.0,
                sleep=sleeps.append, clock=lambda: next(clock))
    c.get_json("https://x.test/a")
    c.get_json("https://x.test/b")
    assert len(sleeps) == 1 and abs(sleeps[0] - 0.8) < 1e-6


import pytest

from app.sources.base import says_closed


@pytest.mark.parametrize("text", [
    "Sorry, this company is no longer accepting applications for this role.",
    "This job is no longer available.",
    "The position has been filled. Thank you for your interest.",
    "This job posting has expired.",
    "The job you are trying to apply for has been filled.",
    "This posting is closed and no longer accepting applications",
    "This position is no longer open.",
    "Applications are now closed for this role.",
])
def test_says_closed_on_closed_wording(text):
    assert says_closed(text)


@pytest.mark.parametrize("text", [
    "Software Engineer Intern. Apply now! We are accepting applications on a rolling basis.",
    "About the role: build closed-loop control systems. Benefits: 401k.",
    "",
    None,
])
def test_says_closed_false_on_open_pages(text):
    assert not says_closed(text)
