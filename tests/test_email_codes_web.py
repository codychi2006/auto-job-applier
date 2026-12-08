"""Profile: the Gmail address and app password the app reads verification codes with, and Test connection."""
import pytest
from fastapi.testclient import TestClient

from app import mailcodes

PW = "abcd efgh ijkl mnop"


@pytest.fixture
def client(tmp_db):
    from app.main import app
    return TestClient(app)


def test_save_address_and_password(client, tmp_db):
    client.post("/profile", data={"gmail_address": " me@gmail.com ", "gmail_app_password": PW},
                follow_redirects=False)
    assert tmp_db.get_setting("gmail_address", "") == "me@gmail.com"
    assert tmp_db.get_setting("gmail_app_password", "") == PW


def test_blank_password_keeps_saved_one(client, tmp_db):
    tmp_db.set_setting("gmail_app_password", PW)
    client.post("/profile", data={"gmail_address": "me@gmail.com", "gmail_app_password": ""}, follow_redirects=False)
    assert tmp_db.get_setting("gmail_app_password", "") == PW


def test_forget_clears_password(client, tmp_db):
    tmp_db.set_setting("gmail_app_password", PW)
    client.post("/profile", data={"gmail_address": "me@gmail.com", "gmail_forget": "1"}, follow_redirects=False)
    assert tmp_db.get_setting("gmail_app_password", "") == ""


def test_page_never_shows_saved_password(client, tmp_db):
    tmp_db.set_setting("gmail_address", "me@gmail.com")
    tmp_db.set_setting("gmail_app_password", PW)
    html = client.get("/profile").text
    assert "Email codes" in html and "me@gmail.com" in html and "abcd" not in html
    assert "myaccount.google.com/apppasswords" in html


def test_connection_ok(client, tmp_db, monkeypatch):
    monkeypatch.setattr(mailcodes, "test_connection", lambda *a, **k: None)
    r = client.post("/profile/test-email")
    assert "Connected to Gmail" in r.text


def test_connection_error_shown(client, tmp_db, monkeypatch):
    monkeypatch.setattr(mailcodes, "test_connection", lambda *a, **k: "Gmail refused the sign-in: Invalid credentials")
    r = client.post("/profile/test-email")
    assert "Invalid credentials" in r.text
