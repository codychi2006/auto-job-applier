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


def test_instructions_say_a_choice_control_needs_one_of_its_choices():
    """The form eval's misses: Degree answered with profile:degree ("Bachelor of Science", not a choice), month and
    year dropdowns with profile:grad_date, and "GPA of 3.0 or higher?" with the GPA itself."""
    t = ai.READ_INSTRUCTIONS
    assert "profile_key only for text boxes" in t
    # The examples differ from the eval set's own questions, so the eval still measures a new page.
    assert "month and year" in t and "Bachelor's Degree" not in t and "GPA" not in t
    assert "Yes or No" in t


from app.ai_models import ChoicePick, ReadItem  # noqa: E402

OUTLINE = ('Application\n'
           '[c0] radio_group "Will you have finished your degree by June 2028?" choices: Yes | No empty [required]\n'
           '[c1] select "Degree" choices: Associate | Bachelor of Science | Master of Science empty\n'
           '[c2] text "GPA" empty\n'
           '[c3] select "Country" choices: Canada | United States empty')
PROFILE = {"grad_date": "May 2028", "degree": "Bachelor of Science", "gpa": "3.7", "location": "Columbus, OH"}


def _item(cid, key, do="choose"):
    return ReadItem(question=cid, controls=[cid], do=do, profile_key=key, source="profile")


def test_profile_key_on_a_choice_question_becomes_one_of_its_choices(tmp_db):
    """The last form-eval miss: a yes/no question about a Profile detail answered with the detail itself."""
    read = PageRead(items=[_item("c0", "grad_date"), _item("c1", "degree"), _item("c2", "gpa", do="type")],
                    disagree=[])
    fake = FakeClient(outputs=[read, ChoicePick(choice="Yes")])
    out = ai.read_page(OUTLINE, PROFILE, [], "", {"title": "SWE"}, client=fake)
    by = {i.controls[0]: i for i in out.items}
    assert by["c0"].value == "Yes" and by["c0"].profile_key is None and by["c0"].source == "profile"
    assert by["c1"].value == "Bachelor of Science" and by["c1"].profile_key is None  # already a choice: no call
    assert by["c2"].profile_key == "gpa"  # a text box keeps its key
    assert len(fake.calls) == 2
    asked = fake.calls[1]["messages"][0]["content"]
    assert "finished your degree by June 2028" in asked and "May 2028" in asked


def test_no_matching_choice_leaves_the_question_to_you(tmp_db):
    read = PageRead(items=[_item("c0", "grad_date")], disagree=[])
    out = ai.read_page(OUTLINE, PROFILE, [], "", {"title": "SWE"},
                       client=FakeClient(outputs=[read, ChoicePick(choice=None)]))
    assert out.items[0].do == "ask" and out.items[0].profile_key is None


def test_contact_keys_on_a_dropdown_are_never_sent(tmp_db):
    read = PageRead(items=[_item("c3", "location")], disagree=[])
    fake = FakeClient(outputs=[read])
    out = ai.read_page(OUTLINE, PROFILE, [], "", {"title": "SWE"}, client=fake)
    assert out.items[0].profile_key == "location" and len(fake.calls) == 1
