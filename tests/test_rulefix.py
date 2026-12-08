"""Fix with Claude: C says what's wrong with one learned rule; Claude rewrites it as the same kind of rule."""
import pytest

from app import ai_models as m


def asker(out):
    """A stand-in for Claude: records what it was asked, answers out."""
    seen = []

    def ask(model, rule_text, note, context=""):
        seen.append({"model": model, "rule": rule_text, "note": note, "context": context})
        return out
    ask.seen = seen
    return ask


def test_choice_match_fixed_in_place(tmp_db):
    from app import rulefix, rules
    rules.remembering(lambda q, a, o: "3.75 - 4.00")("GPA", "3.6", ["Below 3.5", "3.5 - 3.74", "3.75 - 4.00"])
    r = rules.choice_matches()[0]
    ask = asker(m.ChoiceFix(choice="3.5 - 3.74", note="3.6 is in 3.5 - 3.74"))
    rulefix.fix_rule("choice", {k: r[k] for k in ("norm_answer", "options_sig", "strict")}, "3.6 isn't 3.75+", ask)
    got = rules.choice_matches()[0]
    assert got["choice"] == "3.5 - 3.74" and got["fixed"] == "3.6 isn't 3.75+"
    assert "3.5 - 3.74" in ask.seen[0]["context"] and "3.75 - 4.00" in ask.seen[0]["rule"] and ask.seen[0]["note"] == "3.6 isn't 3.75+"
    assert rules.saved_pick("GPA", "3.6", ["Below 3.5", "3.5 - 3.74", "3.75 - 4.00"]) == "3.5 - 3.74"


def test_choice_outside_the_list_refused(tmp_db):
    from app import rulefix, rules
    rules.remembering(lambda q, a, o: "Yes")("Sponsor?", "no", ["Yes", "No"])
    r = rules.choice_matches()[0]
    with pytest.raises(rulefix.CantFix):
        rulefix.fix_rule("choice", {k: r[k] for k in ("norm_answer", "options_sig", "strict")}, "wrong",
                         asker(m.ChoiceFix(choice="Nope", note="")))
    assert rules.choice_matches()[0]["choice"] == "Yes"


def test_choice_none_fits(tmp_db):
    from app import rulefix, rules
    rules.remembering(lambda q, a, o: "Yes")("Sponsor?", "maybe", ["Yes", "No"])
    r = rules.choice_matches()[0]
    rulefix.fix_rule("choice", {k: r[k] for k in ("norm_answer", "options_sig", "strict")}, "neither",
                     asker(m.ChoiceFix(choice=None, note="")))
    assert rules.choice_matches()[0]["choice"] is None


def test_new_choice_match_keeps_its_choices(tmp_db):
    from app import rules
    rules.remembering(lambda q, a, o: "No")("Sponsor?", "no", ["Yes", "No"])
    assert rules.choice_matches()[0]["options"] == ["Yes", "No"]


def test_field_fix_replaced_with_a_safe_fix(tmp_db):
    from app import fieldfix, rulefix
    fieldfix.save_fix("jobs.x.com", "Skills", "text", {"fix": "type_enter", "pattern": "", "text": ""})
    row = fieldfix.field_fixes()[0]
    rulefix.fix_rule("fieldfix", {k: row[k] for k in ("host", "label_norm", "field_type")},
                     "Enter skips entries", asker(m.FieldFix(fix="type_keys")))
    row = fieldfix.field_fixes()[0]
    assert row["fix"]["fix"] == "type_keys" and row["fixed"] == "Enter skips entries"
    assert fieldfix.saved_fix("jobs.x.com", "Skills", "text")["fix"] == "type_keys"


def test_field_fix_none_means_forget(tmp_db):
    from app import fieldfix, rulefix
    fieldfix.save_fix("jobs.x.com", "Skills", "text", {"fix": "type_enter", "pattern": "", "text": ""})
    row = fieldfix.field_fixes()[0]
    msg = rulefix.fix_rule("fieldfix", {k: row[k] for k in ("host", "label_norm", "field_type")},
                           "just type it normally", asker(m.FieldFix(fix="none")))
    assert fieldfix.field_fixes() == [] and "normal" in msg.lower()


def test_reading_fixed(tmp_db):
    from app import answers, rulefix
    answers.read_field("Pls specify", "text", interpreter=lambda *a: ("What is your preferred name?", "short"))
    key = answers.readings()[0]["norm_raw"]
    rulefix.fix_rule("reading", {"norm_raw": key}, "that's just helper text",
                     asker(m.ReadingFix(is_question=False, question="", answer_type="text", note="")))
    assert answers.read_field("Pls specify", "text").is_question is False
    assert answers.readings()[0]["fixed"] == "that's just helper text"


def test_question_match_to_another_saved_question(tmp_db):
    from app import answers, rulefix
    a = answers.record("Are you authorized to work in the US?", "select", "Yes", "new", job_id=1)
    b = answers.record("Will you need sponsorship?", "select", "No", "new", job_id=1)
    answers.lookup("Do you require a visa?", "select", matcher=lambda t, c: a, classifier=answers.rule_kind)
    key = answers.question_matches()[0]["norm_text"]
    ask = asker(m.QuestionMatchFix(question_id=b, note=""))
    rulefix.fix_rule("match", {"norm_text": key}, "it's about sponsorship", ask)
    assert "Will you need sponsorship?" in ask.seen[0]["context"]
    assert answers.lookup("Do you require a visa?", "select", matcher=None, classifier=answers.rule_kind).question_id == b


def test_question_match_unknown_id_refused(tmp_db):
    from app import answers, rulefix
    a = answers.record("Are you authorized to work in the US?", "select", "Yes", "new", job_id=1)
    answers.lookup("Do you require a visa?", "select", matcher=lambda t, c: a, classifier=answers.rule_kind)
    with pytest.raises(rulefix.CantFix):
        rulefix.fix_rule("match", {"norm_text": answers.question_matches()[0]["norm_text"]}, "x",
                         asker(m.QuestionMatchFix(question_id=999, note="")))


def test_question_rule_rewritten(tmp_db):
    from app import rulefix
    tmp_db.save_question_rule("jobs.x.com", "Are you over 18", False)
    rulefix.fix_rule("question", {"host": "jobs.x.com", "question": "Are you over 18"}, "it's required",
                     asker(m.QuestionRuleFix(question="Are you at least 18 years old?", required=True, note="")))
    rows = tmp_db.question_rules()
    assert [(r["question"], r["required"], r["fixed"]) for r in rows] == [
        ("Are you at least 18 years old?", 1, "it's required")]


def test_page_steps_rewritten(tmp_db):
    from app import rulefix
    tmp_db.save_page_pattern("jobs.x.com", "fp1", "gate", "click", "Apply", "Apply gate")
    ask = asker(m.PageSteps(steps=[m.PageStep(do="click", target="Continue as guest")], note="clicks Continue as guest"))
    rulefix.fix_rule("page", {"host": "jobs.x.com", "fingerprint": "fp1"}, "continue as a guest", ask)
    p = tmp_db.page_pattern("jobs.x.com", "fp1")
    assert p["action"] == "steps" and p["steps"][0]["target"] == "Continue as guest" and p["fixed"] == "continue as a guest"


@pytest.mark.parametrize("step,why", [
    (m.PageStep(do="click", target="Submit Application"), "submit"),
    (m.PageStep(do="type", target="Password", value="x"), "password"),
    (m.PageStep(do="type", target="Name", profile_key="shoe_size"), "profile"),
])
def test_unsafe_page_steps_refused(tmp_db, step, why):
    from app import rulefix
    tmp_db.save_page_pattern("jobs.x.com", "fp1", "gate", "click", "Apply", "Apply gate")
    with pytest.raises(rulefix.CantFix) as e:
        rulefix.fix_rule("page", {"host": "jobs.x.com", "fingerprint": "fp1"}, "x",
                         asker(m.PageSteps(steps=[step], note="")))
    assert why in str(e.value).lower()
    assert tmp_db.page_pattern("jobs.x.com", "fp1")["action"] == "click"


def test_gone_rule(tmp_db):
    from app import rulefix
    with pytest.raises(rulefix.CantFix):
        rulefix.fix_rule("reading", {"norm_raw": "nope"}, "x", asker(None))


def test_relearned_rule_is_no_longer_marked_fixed(tmp_db):
    from app import fieldfix, rulefix
    fieldfix.save_fix("jobs.x.com", "Skills", "text", {"fix": "type_enter", "pattern": "", "text": ""})
    row = fieldfix.field_fixes()[0]
    rulefix.fix_rule("fieldfix", {k: row[k] for k in ("host", "label_norm", "field_type")}, "n",
                     asker(m.FieldFix(fix="type_keys")))
    fieldfix.save_fix("jobs.x.com", "Skills", "text", {"fix": "type_enter", "pattern": "", "text": ""})
    assert fieldfix.field_fixes()[0]["fixed"] == ""


def test_ai_fix_rule_sends_rule_and_note(tmp_db):
    from app import ai
    from tests.fakeai import FakeClient
    fc = FakeClient([m.ChoiceFix(choice="No", note="")])
    out = ai.fix_rule(m.ChoiceFix, "Question: Sponsor?", "should be No", client=fc)
    assert out.choice == "No"
    user = fc.calls[0]["messages"][0]["content"]
    assert "Question: Sponsor?" in user and "should be No" in user and fc.calls[0]["output_format"] is m.ChoiceFix
