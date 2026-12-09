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


# ---- a site that asks to verify your email after Submit (Greenhouse's security code, "confirm your email") ----
def test_code_asked_after_submit(page):
    page.goto((FORMS / "submit_then_code.html").as_uri())
    assert filler.submit_application(page, wait_ms=5000) == "verify_code"
    assert page.evaluate("window.presses") == 1


def test_link_asked_after_submit_wins_over_thank_you(page):
    page.goto((FORMS / "submit_then_link.html").as_uri())
    assert filler.submit_application(page, wait_ms=5000) == "verify_link"


def test_emailed_code_typed_into_one_box_per_character(page):
    page.goto((FORMS / "submit_then_code.html").as_uri())
    filler.submit_application(page, wait_ms=5000)
    assert filler.enter_emailed_code(page, "AB12CD34", wait_ms=3000) == "submitted"
    assert page.evaluate("window.entered") == "AB12CD34" and page.evaluate("window.verifies") == 1


def test_emailed_code_typed_into_one_box(page):
    page.goto((FORMS / "submit_then_one_box.html").as_uri())
    assert filler.submit_application(page, wait_ms=5000) == "verify_code"
    assert filler.enter_emailed_code(page, "482913", wait_ms=3000) == "submitted"
    assert page.evaluate("window.entered") == "482913" and page.evaluate("window.verifies") == 1


def test_emailed_code_wrong_is_unconfirmed(page):
    page.goto((FORMS / "submit_then_one_box.html").as_uri())
    filler.submit_application(page, wait_ms=5000)
    assert filler.enter_emailed_code(page, "000000", wait_ms=1500) == "unconfirmed"


def test_no_code_box_presses_nothing(page):
    page.goto((FORMS / "submit_page.html").as_uri())
    assert filler.enter_emailed_code(page, "482913", wait_ms=500) == "unconfirmed"
    assert page.evaluate("window.presses || 0") == 0


def test_link_page_says_verified(page):
    assert filler.link_confirmed(page, (FORMS / "email_confirmed.html").as_uri()) is True
    assert filler.link_confirmed(page, (FORMS / "email_link_expired.html").as_uri()) is False
