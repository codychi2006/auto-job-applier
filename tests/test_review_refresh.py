"""The Review page reloads when a form changes state, even if it changed before the page's first status check."""
import shutil

import pytest
from fastapi.testclient import TestClient

EXE = shutil.which("google-chrome") or shutil.which("chromium")


class FakeRun:
    def __init__(self, state):
        self.state = state

    def snapshot(self):
        return {"slots": [{"job_id": 7, "title": "Software Engineer Intern", "company": "T-Mobile",
                           "state": self.state, "error": None, "page": 3, "auto_pages": []}],
                "active": True, "notice": None, "stopped": False, "size": 1}


def _browser_page(p, client):
    kw = {"executable_path": EXE} if EXE else {}
    browser = p.chromium.launch(headless=True, **kw)
    page = browser.new_page()

    def serve(route):  # every request goes to the app in-process
        path = route.request.url.split("http://app", 1)[1]
        r = client.get(path)
        route.fulfill(status=r.status_code, body=r.content, headers={"content-type": r.headers["content-type"]})
    page.route("http://app/**", serve)
    return browser, page


def test_review_page_reloads_when_state_changed_before_first_check(tmp_db, monkeypatch):
    from playwright.sync_api import sync_playwright

    from app import main, runner
    run = FakeRun("prefilling")
    monkeypatch.setattr(runner, "current", lambda: run)
    client = TestClient(main.app)
    with sync_playwright() as p:
        browser, page = _browser_page(p, client)
        try:
            page.goto("http://app/review")
            assert "prefilling" in page.inner_text("table")
            run.state = "ready"  # prefill finished right after the page was drawn, before its first poll
            page.wait_for_function("() => document.querySelector('table').innerText.includes('ready')",
                                   timeout=7000)
        finally:
            browser.close()


def test_review_page_stays_put_when_nothing_changes(tmp_db, monkeypatch):
    from playwright.sync_api import sync_playwright

    from app import main, runner
    run = FakeRun("ready")
    monkeypatch.setattr(runner, "current", lambda: run)
    client = TestClient(main.app)
    with sync_playwright() as p:
        browser, page = _browser_page(p, client)
        try:
            page.goto("http://app/review")
            page.evaluate("() => { window.MARK = 1; }")
            page.wait_for_timeout(4500)  # two status checks
            assert page.evaluate("() => window.MARK") == 1
        finally:
            browser.close()
