import shutil
from pathlib import Path

import pytest

from app import filler

FORMS = Path(__file__).parent / "fixtures" / "forms"
EXE = shutil.which("google-chrome") or shutil.which("chromium")


@pytest.fixture
def page():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(**({"executable_path": EXE} if EXE else {}))
        yield b.new_page()
        b.close()


def test_submit_confirmed(page):
    page.goto((FORMS / "submit_page.html").as_uri())
    assert filler.submit_application(page, wait_ms=5000) == "submitted"
    assert page.evaluate("window.presses") == 1


def test_submit_with_site_error_is_unconfirmed_and_pressed_once(page):
    page.goto((FORMS / "submit_errors.html").as_uri())
    assert filler.submit_application(page, wait_ms=2000) == "unconfirmed"
    assert page.evaluate("window.presses") == 1


def test_two_submit_buttons_presses_nothing(page):
    page.goto((FORMS / "submit_two.html").as_uri())
    assert filler.submit_application(page, wait_ms=1000) == "no_button"
    assert page.evaluate("window.presses || 0") == 0


def test_thank_you_already_on_the_form_is_not_a_confirmation(page):
    page.goto((FORMS / "submit_interest.html").as_uri())
    assert filler.submit_application(page, wait_ms=1500) == "unconfirmed"
