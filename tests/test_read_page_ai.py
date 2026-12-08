"""Claude reads the page map and says what goes in each control."""
from app import ai
from app.ai_models import PageRead
from tests.fakeai import FakeClient


def test_read_page_sends_outline_and_safe_profile(tmp_db):
    fake = FakeClient(default=PageRead(items=[], disagree=[]))
    ai.read_page('[c1] text "Full name" filled', {"email": "me@x.edu", "gpa": "3.8", "school": "SBU", "phone": "631"},
                 [("Are you 18?", "Yes")], "resume summary",
                 {"title": "SWE", "company": "Acme", "description": "Python"}, client=fake)
    sent = fake.calls[0]["messages"][0]["content"]
    assert "[c1]" in sent and "gpa: 3.8" in sent and "school: SBU" in sent
    assert "me@x.edu" not in sent and "631" not in sent and "email" in sent and "phone" in sent
    assert "Are you 18? -> Yes" in sent and "Acme" in sent and "resume summary" in sent
    assert fake.calls[0]["model"] == ai.writing_model()


def test_instructions_forbid_submit_and_require_sources(tmp_db):
    t = ai.READ_INSTRUCTIONS
    assert "Submit" in t and "guess" in t and "disagree" in t and "rule:" in t


def test_contact_keys():
    assert ai.CONTACT_KEYS == ("first_name", "last_name", "email", "phone", "location", "linkedin", "github", "website")
