import pytest

from app import ai, rules

OPTS = ["Below 3.0", "3.0 - 3.49", "3.5 - 3.74", "3.75 - 4.00"]


def counting(result="3.75 - 4.00"):
    calls = []

    def pick(question, answer, options, strict=False):
        calls.append((question, answer, tuple(options), strict))
        return result
    return pick, calls


def test_pick_asked_once(tmp_db):
    pick, calls = counting()
    p = rules.remembering(pick)
    assert p("GPA", "3.85", OPTS) == "3.75 - 4.00"
    assert p("What is your GPA?", " 3.85 ", list(reversed(OPTS))) == "3.75 - 4.00"
    assert len(calls) == 1


def test_none_remembered(tmp_db):
    pick, calls = counting(None)
    p = rules.remembering(pick)
    assert p("GPA", "3.85", OPTS) is None
    assert p("GPA", "3.85", OPTS) is None
    assert len(calls) == 1


def test_strict_is_separate(tmp_db):
    pick, calls = counting(None)
    p = rules.remembering(pick)
    p("Skills", "Java", ["JavaScript", "Python"], strict=True)
    p("Skills", "Java", ["JavaScript", "Python"])
    assert len(calls) == 2


def test_other_choices_ask_again(tmp_db):
    pick, calls = counting()
    p = rules.remembering(pick)
    p("GPA", "3.85", OPTS)
    p("GPA", "3.85", OPTS + ["Prefer not to say"])
    assert len(calls) == 2


def test_stop_not_saved(tmp_db):
    def stop(*a, **k):
        raise ai.AIStop("out of credit")
    with pytest.raises(ai.AIStop):
        rules.remembering(stop)("GPA", "3.85", OPTS)
    assert rules.choice_matches() == []


def test_saved_pick_without_claude(tmp_db):
    pick, _ = counting()
    rules.remembering(pick)("GPA", "3.85", OPTS)
    assert rules.saved_pick("GPA", "3.85", OPTS) == "3.75 - 4.00"
    assert rules.saved_pick("GPA", "3.20", OPTS) is None


def test_forget_choice_match(tmp_db):
    pick, calls = counting()
    p = rules.remembering(pick)
    p("GPA", "3.85", OPTS)
    m = rules.choice_matches()
    assert len(m) == 1 and m[0]["choice"] == "3.75 - 4.00" and m[0]["question"] == "GPA"
    rules.forget_choice_match(m[0]["norm_answer"], m[0]["options_sig"], m[0]["strict"])
    p("GPA", "3.85", OPTS)
    assert len(calls) == 2
