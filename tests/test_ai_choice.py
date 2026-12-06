from app import ai
from app.ai_models import ChoicePick, FieldMeaning
from tests.fakeai import FakeClient

GPA = ["Below 3.0", "3.0 - 3.49", "3.5 - 3.74", "3.75 - 4.00"]


def test_pick_choice_returns_listed_option(tmp_db):
    fake = FakeClient(default=ChoicePick(choice="3.75 - 4.00"))
    assert ai.pick_choice("What is your GPA?", "3.85", GPA, client=fake) == "3.75 - 4.00"
    user = fake.calls[0]["messages"][0]["content"]
    assert "3.85" in user and "3.5 - 3.74" in user


def test_pick_choice_rejects_unlisted(tmp_db):
    assert ai.pick_choice("GPA", "3.85", GPA, client=FakeClient(default=ChoicePick(choice="4.0"))) is None


def test_pick_choice_none_means_no_guess(tmp_db):
    assert ai.pick_choice("GPA", "3.85", GPA, client=FakeClient(default=ChoicePick(choice=None))) is None


def test_pick_choice_matches_case_insensitively(tmp_db):
    fake = FakeClient(default=ChoicePick(choice=" yes, i UNDERSTAND "))
    assert ai.pick_choice("Reminder", "Yes", ["Yes, I understand", "No"], client=fake) == "Yes, I understand"


def test_pick_choice_empty_options_no_call(tmp_db):
    fake = FakeClient()
    assert ai.pick_choice("GPA", "3.85", [], client=fake) is None
    assert fake.calls == []


def test_pick_choice_strict_says_so(tmp_db):
    fake = FakeClient(default=ChoicePick(choice=None))
    ai.pick_choice("Skill", "Java", ["JavaScript"], client=fake, strict=True)
    assert "JavaScript" in fake.calls[0]["messages"][0]["content"]
    assert "different" in fake.calls[0]["system"][0]["text"].lower()


def test_interpret_field_returns_meaning(tmp_db):
    fake = FakeClient(default=FieldMeaning(question="What is your GPA?", kind="short", is_question=True,
                                           answer_type="number"))
    out = ai.interpret_field("", "textarea", [], "Please feel free to write in your GPA below", client=fake)
    assert (out.question, out.kind, out.is_question, out.answer_type) == ("What is your GPA?", "short", True, "number")
    assert "write in your GPA" in fake.calls[0]["messages"][0]["content"]
    instr = fake.calls[0]["system"][0]["text"].lower()
    assert "not a question" in instr and "search" in instr


def test_interpret_field_blank_falls_back_to_label(tmp_db):
    fake = FakeClient(default=FieldMeaning(question="  ", kind="short"))
    out = ai.interpret_field("Pronouns", "text", [], "", client=fake)
    assert (out.question, out.is_question, out.answer_type) == ("Pronouns", True, "text")


def test_interpret_field_not_a_question(tmp_db):
    fake = FakeClient(default=FieldMeaning(question="Which option do you select?", kind="short", is_question=False,
                                           answer_type="choice"))
    assert ai.interpret_field("", "text", [], "Select...", client=fake).is_question is False
