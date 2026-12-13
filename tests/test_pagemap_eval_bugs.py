"""Page-reading bugs the form eval found: number-only dropdowns lost their choices, and a checkbox inside its own
label took the previous question's text."""
import shutil
from pathlib import Path

import pytest

from app import pagemap

PAGE = Path(__file__).parent / "fixtures" / "forms" / "numbers_and_boxes.html"
EXE = shutil.which("google-chrome") or shutil.which("chromium")


@pytest.fixture(scope="module")
def controls():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, **({"executable_path": EXE} if EXE else {}))
        try:
            page = b.new_page()
            page.goto(PAGE.as_uri())
            pm = pagemap.page_map(page)
        finally:
            b.close()
    return {c.label: c for c in pm.controls.values()}


def test_number_only_dropdown_keeps_its_choices(controls):
    assert controls["Start year"].options == ["2027", "2028"]
    assert controls["Years of Python experience"].options == ["0", "1", "2", "3+"]


def test_dash_placeholder_still_blank(controls):
    assert controls["Shift"].options == ["Day", "Night"]
    assert controls["Shift"].filled is False


def test_lone_checkbox_takes_its_own_label(controls):
    boxes = {c.label for c in controls.values() if c.kind == "checkbox"}
    assert boxes == {"I agree to the privacy notice", "Text me about my application",
                     "Keep me in mind for other roles"}
