"""Rule exceptions (one site, one question) and in-place replacement of Claude-made rules."""
from app import answers, db, rules


def test_exception_round_trip(tmp_db):
    rules.save_exception("acme.com", "Phone Extension", "profile_map", "", "skip", "not the phone number")
    got = rules.exception_for("acme.com", "phone  extension*")
    assert got["better_kind"] == "skip" and got["reason"] == "not the phone number" and got["rule_kind"] == "profile_map"
    assert rules.exception_for("other.com", "Phone Extension") is None
    assert rules.exception_for("acme.com", "Phone") is None
    assert rules.exceptions()[0]["uses"] == 1
    rules.forget_exception("acme.com", got["question_norm"], "profile_map")
    assert rules.exception_for("acme.com", "Phone Extension") is None


def test_replace_choice_match(tmp_db):
    pick = rules.remembering(lambda q, a, opts, strict=False: "3.5 - 3.74")
    opts = ["3.5 - 3.74", "3.75 - 4.00"]
    assert pick("GPA range", "3.85", opts) == "3.5 - 3.74"
    key = f"3.85|{rules.options_sig(opts)}|0"
    assert rules.replace_rule("choice_match", key, "3.75 - 4.00", "value", "3.85 is above 3.75")
    assert rules.saved_pick("GPA range", "3.85", opts) == "3.75 - 4.00"


def test_replace_question_match(tmp_db):
    a = answers.record("Are you 18 or older?", "radio", "Yes", "new", None)
    b = answers.record("Will you need visa sponsorship?", "radio", "No", "new", None)
    answers.lookup("Do you require sponsorship now or later?", "radio", matcher=lambda t, c: a,
                   classifier=lambda t, f: "short")
    assert rules.replace_rule("question_match", answers.normalize("Do you require sponsorship now or later?"),
                              "Will you need visa sponsorship?", "value", "it asks about sponsorship")
    got = answers.lookup("Do you require sponsorship now or later?", "radio", matcher=None, classifier=None)
    assert got.question_id == b and got.answer == "No"


def test_replace_question_match_unknown_question_is_false(tmp_db):
    a = answers.record("Are you 18 or older?", "radio", "Yes", "new", None)
    answers.lookup("Age check", "radio", matcher=lambda t, c: a, classifier=lambda t, f: "short")
    assert not rules.replace_rule("question_match", answers.normalize("Age check"), "No such question", "value", "x")


def test_replace_reading_to_skip(tmp_db):
    answers.read_field("Select...", "text", interpreter=lambda *a: ("What do you select?", "short"))
    assert rules.replace_rule("reading", answers.normalize("Select..."), "", "skip", "placeholder text")
    assert answers.read_field("Select...", "text").is_question is False


def test_profile_map_cant_be_replaced(tmp_db):
    assert rules.replace_rule("profile_map", "phone", "", "skip", "x") is False


def test_read_pages_round_trip(tmp_db):
    assert not rules.read_page_known("acme.com", "abc")
    rules.mark_read("acme.com", "abc")
    assert rules.read_page_known("acme.com", "abc")
