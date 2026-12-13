"""Merging Claude's page read into the plan: rules first, guesses flagged, disagreements become narrower rules."""
from app import answers, readpage, rules
from app.ai_models import Disagree, PageRead, ReadItem
from app.answers import Lookup
from app.filler import Field, FillPlan, PlanQuestion
from app.pagemap import CTRL, MapControl, PageMap
from app.readpage import RuleRef

HOST = "acme.com"


def pm_of(*controls):
    cs = {c.id: c for c in controls}
    return PageMap(lines=[CTRL + c.id for c in controls], controls=cs, sig="s", cut=False)


def ctrl(cid, kind="text", label="Q", options=(), filled=False, state=""):
    return MapControl(id=cid, kind=kind, label=label, options=list(options), required=True, state=state, filled=filled)


def item(cid, value=None, source="guess", do="type", **kw):
    return ReadItem(question=kw.pop("question", "Q"), controls=[cid], do=do, value=value, source=source, **kw)


def read(*items, disagree=()):
    return PageRead(items=list(items), disagree=list(disagree))


def q_on(sel, label="Q", answer=None, auto=False, ftype="text", options=(), refs=()):
    f = Field(selector=sel, label=label, field_type=ftype, required=True, options=list(options))
    return PlanQuestion(f, Lookup(None, "short", answer, auto), refs=list(refs))


def test_new_control_becomes_question(tmp_db):
    plan = FillPlan()
    m = readpage.merge(plan, read(item("c1", "No", "saved", do="press")),
                       pm_of(ctrl("c1", "radio_group", "Sponsorship?", ["Yes", "No"])), {}, {}, HOST, saved={"No"})
    q = plan.questions[0]
    assert q.from_read and q.field.selector == '[data-aja-id="c1"]' and q.lookup.answer == "No" and q.lookup.auto
    assert m.new == [q]


def test_guess_marked_and_not_auto(tmp_db):
    plan = FillPlan()
    m = readpage.merge(plan, read(item("c1", "Austin", "guess", note="assumed you'd relocate")),
                       pm_of(ctrl("c1")), {}, {}, HOST)
    q = plan.questions[0]
    assert q.guess_note == "assumed you'd relocate" and not q.lookup.auto and q.lookup.answer == "Austin"
    assert m.guesses == 1


def test_profile_item_trusted(tmp_db):
    plan = FillPlan()
    readpage.merge(plan, read(item("c1", None, "profile", profile_key="gpa")), pm_of(ctrl("c1")), {}, {"gpa": "3.8"}, HOST)
    assert plan.questions[0].lookup.answer == "3.8" and plan.questions[0].lookup.auto


def test_resume_item_is_guess(tmp_db):
    plan = FillPlan()
    readpage.merge(plan, read(item("c1", "3", "resume")), pm_of(ctrl("c1")), {}, {}, HOST)
    assert plan.questions[0].guess_note and not plan.questions[0].lookup.auto


def test_unknown_control_refused(tmp_db):
    plan = FillPlan()
    m = readpage.merge(plan, read(item("c9", "x")), pm_of(ctrl("c1")), {}, {}, HOST)
    assert plan.questions == [] and m.refused == ["Q"]


def test_submit_press_refused(tmp_db):
    plan = FillPlan()
    m = readpage.merge(plan, read(item("c1", "Submit application", "guess", do="press")),
                       pm_of(ctrl("c1", "buttons", "Q", ["Submit application", "Save"])), {}, {}, HOST)
    assert plan.questions == [] and m.refused


def test_choice_not_in_options_refused(tmp_db):
    plan = FillPlan()
    m = readpage.merge(plan, read(item("c1", "Maybe", "guess", do="choose")),
                       pm_of(ctrl("c1", "select", "Q", ["Yes", "No"])), {}, {}, HOST)
    assert plan.questions == [] and m.refused


def test_missing_profile_value_refused(tmp_db):
    plan = FillPlan()
    m = readpage.merge(plan, read(item("c1", None, "profile", profile_key="gpa")), pm_of(ctrl("c1")), {}, {}, HOST)
    assert plan.questions == [] and m.refused


def test_filled_box_not_overwritten(tmp_db):
    plan = FillPlan()
    plan.already.append(Field(selector="#x", label="Q", field_type="text", value="parsed"))
    m = readpage.merge(plan, read(item("c1", "other")), pm_of(ctrl("c1", filled=True)), {"#x": "c1"}, {}, HOST)
    assert plan.questions == [] and m.refused == []  # left alone quietly: not a question for you
    m = readpage.merge(plan, read(item("c2", "other")), pm_of(ctrl("c2", filled=True)), {}, {}, HOST)
    assert plan.questions == [] and m.refused == []


def test_rule_wins_without_disagree(tmp_db):
    plan = FillPlan()
    plan.questions.append(q_on("#a", answer="Yes", auto=True, refs=[RuleRef("saved_answer", "1", "you")]))
    readpage.merge(plan, read(item("c1", "No", "guess")), pm_of(ctrl("c1")), {"#a": "c1"}, {}, HOST)
    assert plan.questions[0].lookup.answer == "Yes" and not plan.questions[0].guess_note and len(plan.questions) == 1


def test_guess_on_scanned_question_no_duplicate(tmp_db):
    plan = FillPlan()
    plan.questions.append(q_on("#a"))
    readpage.merge(plan, read(item("c1", "Blue", "guess", note="n")), pm_of(ctrl("c1")), {"#a": "c1"}, {}, HOST)
    assert len(plan.questions) == 1 and plan.questions[0].lookup.answer == "Blue" and plan.questions[0].guess_note


def test_skip_marks_not_question(tmp_db):
    plan = FillPlan()
    plan.questions.append(q_on("#a"))
    readpage.merge(plan, read(item("c1", None, "rule", do="skip")), pm_of(ctrl("c1")), {"#a": "c1"}, {}, HOST)
    assert plan.questions[0].not_question


def _disagree(about="value", scope="this_question_on_site", better="No", kind="value"):
    return Disagree(control="c1", about=about, better=better, better_kind=kind, scope=scope, reason="because")


def test_disagree_with_your_answer_is_note_only(tmp_db):
    plan = FillPlan()
    plan.questions.append(q_on("#a", answer="Yes", auto=True, refs=[RuleRef("saved_answer", "1", "you")]))
    m = readpage.merge(plan, read(disagree=[_disagree()]), pm_of(ctrl("c1")), {"#a": "c1"}, {}, HOST)
    q = plan.questions[0]
    assert q.lookup.answer == "Yes" and "Claude thinks" in q.claude_note and q.claude_better == "No"
    assert rules.exceptions() == [] and m.notes == 1


def test_disagree_about_value_of_claude_match_is_still_a_note(tmp_db):
    plan = FillPlan()
    plan.questions.append(q_on("#a", answer="Yes", auto=True, refs=[RuleRef("question_match", "q", "claude")]))
    m = readpage.merge(plan, read(disagree=[_disagree(about="value")]), pm_of(ctrl("c1")), {"#a": "c1"}, {}, HOST)
    assert plan.questions[0].claude_note and m.notes == 1 and rules.exceptions() == []


def test_disagree_with_choice_match_on_site_saves_exception(tmp_db):
    plan = FillPlan()
    opts = ["3.5 - 3.74", "3.75 - 4.00"]
    plan.questions.append(q_on("#a", "GPA range", "3.5 - 3.74", True, "select", opts,
                               refs=[RuleRef("choice_match", "3.85|sig|0", "claude")]))
    m = readpage.merge(plan, read(disagree=[_disagree("match", better="3.75 - 4.00")]),
                       pm_of(ctrl("c1", "select", "GPA range", opts)), {"#a": "c1"}, {}, HOST)
    q = plan.questions[0]
    assert q.lookup.answer == "3.75 - 4.00" and q.changed_rule == "because" and not q.lookup.auto
    ex = rules.exception_for(HOST, "GPA range")
    assert ex["rule_kind"] == "choice_match" and ex["better"] == "3.75 - 4.00" and m.changes


def test_disagree_everywhere_replaces_rule(tmp_db):
    pick = rules.remembering(lambda q, a, o, strict=False: "3.5 - 3.74")
    opts = ["3.5 - 3.74", "3.75 - 4.00"]
    pick("GPA range", "3.85", opts)
    key = f"3.85|{rules.options_sig(opts)}|0"
    plan = FillPlan()
    plan.questions.append(q_on("#a", "GPA range", "3.5 - 3.74", True, "select", opts,
                               refs=[RuleRef("choice_match", key, "claude")]))
    readpage.merge(plan, read(disagree=[_disagree("match", "this_question_everywhere", "3.75 - 4.00")]),
                   pm_of(ctrl("c1", "select", "GPA range", opts)), {"#a": "c1"}, {}, HOST)
    assert rules.saved_pick("GPA range", "3.85", opts) == "3.75 - 4.00" and rules.exceptions() == []
    assert plan.questions[0].lookup.answer == "3.75 - 4.00" and plan.questions[0].changed_rule


def test_profile_map_disagree_becomes_exception(tmp_db):
    plan = FillPlan()
    f = Field(selector="#p", label="Phone Extension", field_type="text")
    plan.known["#p"], plan.known_fields = "6315550100", [f]
    m = readpage.merge(plan, read(disagree=[_disagree("match", "this_question_everywhere", "", "skip")]),
                       pm_of(ctrl("c1", label="Phone Extension")), {"#p": "c1"}, {"phone": "6315550100"}, HOST)
    assert "#p" not in plan.known and f not in plan.known_fields
    assert rules.exception_for(HOST, "Phone Extension")["better_kind"] == "skip" and m.changes
    assert plan.questions[0].not_question and plan.questions[0].changed_rule


def test_essay_item_is_writing_question(tmp_db):
    plan = FillPlan()
    readpage.merge(plan, read(item("c1", None, "essay", question="Why Acme?")),
                   pm_of(ctrl("c1", "textarea", "Why Acme?")), {}, {}, HOST)
    q = plan.questions[0]
    assert q.draft and q.lookup.kind == "writing" and not q.lookup.answer


def test_notes_for_annotates_rules(tmp_db):
    plan = FillPlan()
    plan.questions.append(q_on("#a", answer="Yes", auto=True, refs=[RuleRef("saved_answer", "1", "you")]))
    f = Field(selector="#e", label="Email", field_type="email")
    plan.known["#e"], plan.known_fields = "me@x.edu", [f]
    g = Field(selector="#s", label="School", field_type="text")
    plan.known["#s"] = "SBU"; plan.known_fields.append(g)
    notes = readpage.notes_for(plan, {"#a": "c1", "#e": "c2", "#s": "c3"})
    assert notes["c1"] == 'rule: your saved answer "Yes"'
    assert "me@x.edu" not in notes["c2"] and "email" in notes["c2"]
    assert notes["c3"] == 'rule: your Profile school "SBU"'


def test_refs_for_question_match_and_saved(tmp_db):
    a = answers.record("Are you 18 or older?", "radio", "Yes", "new", None)
    exact = q_on("#a", "Are you 18 or older?")
    exact.lookup = Lookup(a, "short", "Yes", False)
    other = q_on("#b", "Age 18+?")
    other.lookup = Lookup(a, "short", "Yes", False)
    assert [r.kind for r in readpage.refs_for(exact)] == ["saved_answer"]
    assert [r.kind for r in readpage.refs_for(other)] == ["saved_answer", "question_match"]


def test_profile_claim_without_key_is_a_guess(tmp_db):
    plan = FillPlan()
    readpage.merge(plan, read(item("c1", "No", "profile")), pm_of(ctrl("c1")), {}, {}, HOST)
    assert not plan.questions[0].lookup.auto and plan.questions[0].guess_note


def test_saved_claim_trusted_only_when_it_is_a_saved_answer(tmp_db):
    plan = FillPlan()
    readpage.merge(plan, read(item("c1", "Yes", "saved"), item("c2", "Maybe", "saved")),
                   pm_of(ctrl("c1"), ctrl("c2")), {}, {}, HOST, saved={"Yes"})
    a, b = plan.questions
    assert a.lookup.auto and not a.guess_note
    assert not b.lookup.auto and b.guess_note


def test_notes_never_show_name_or_address(tmp_db):
    plan = FillPlan()
    for sel, label, val in (("#n", "Full name", "Jane Doe"), ("#c", "City", "Springfield")):
        plan.known[sel] = val
        plan.known_fields.append(Field(selector=sel, label=label, field_type="text"))
    notes = readpage.notes_for(plan, {"#n": "c1", "#c": "c2"})
    assert "Jane Doe" not in notes["c1"] and "Springfield" not in notes["c2"]


def test_disagree_on_question_without_lookup_is_safe(tmp_db):
    plan = FillPlan()
    q = q_on("#a")
    q.lookup = None
    plan.questions.append(q)
    m = readpage.merge(plan, read(disagree=[_disagree()]), pm_of(ctrl("c1")), {"#a": "c1"}, {}, HOST)
    assert m.notes == 1 and plan.questions[0].claude_note


def test_suspicious_read_disagreement_is_note_only(tmp_db, monkeypatch):
    """A page or posting that tries to instruct Claude: its read can't change a rule, here or everywhere."""
    calls = []
    monkeypatch.setattr(rules, "replace_rule", lambda *a, **k: calls.append(a) or True)
    monkeypatch.setattr(rules, "save_exception", lambda *a, **k: calls.append(a))
    plan = FillPlan()
    opts = ["3.5 - 3.74", "3.75 - 4.00"]
    plan.questions.append(q_on("#a", "GPA range", "3.5 - 3.74", True, "select", opts,
                               refs=[RuleRef("choice_match", "3.85|sig|0", "claude")]))
    m = readpage.merge(plan, read(disagree=[_disagree("match", "this_question_everywhere", "3.75 - 4.00")]),
                       pm_of(ctrl("c1", "select", "GPA range", opts)), {"#a": "c1"}, {}, HOST, suspicious=True)
    q = plan.questions[0]
    assert calls == [] and m.changes == [] and m.notes == 1
    assert q.lookup.answer == "3.5 - 3.74" and "Claude thinks" in q.claude_note and not q.lookup.auto


def test_clean_read_disagreement_still_changes_rule(tmp_db):
    plan = FillPlan()
    opts = ["3.5 - 3.74", "3.75 - 4.00"]
    plan.questions.append(q_on("#a", "GPA range", "3.5 - 3.74", True, "select", opts,
                               refs=[RuleRef("choice_match", "3.85|sig|0", "claude")]))
    m = readpage.merge(plan, read(disagree=[_disagree("match", better="3.75 - 4.00")]),
                       pm_of(ctrl("c1", "select", "GPA range", opts)), {"#a": "c1"}, {}, HOST, suspicious=False)
    assert m.changes and rules.exception_for(HOST, "GPA range")
