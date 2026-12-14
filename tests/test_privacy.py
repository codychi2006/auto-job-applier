from app import privacy

PROFILE = {"first_name": "Cody", "last_name": "Chiwell", "email": "cody.c@example.edu", "phone": "(631) 555-0199",
           "linkedin": "https://www.linkedin.com/in/codyc", "github": "https://github.com/codyc",
           "website": "https://codyc.dev", "school": "Stony Brook University", "gpa": "3.85", "location": "Stony Brook, NY"}

RESUME = ("Cody Chiwell\ncody.c@example.edu | 631.555.0199 | linkedin.com/in/codyc | github.com/codyc | codyc.dev\n"
          "Stony Brook University, B.S. Computer Science, GPA 3.85, May 2027 (2027-05)\n"
          "Algorithms tutor. Cody led a team; Chiwell Lab intern. Other contact: jane@x.org, +1 212-555-0101")


def test_redact_profile_values():
    out = privacy.redact(RESUME, PROFILE)
    for leak in ("Cody", "Chiwell", "cody.c@example.edu", "631.555.0199", "linkedin.com/in/codyc", "github.com/codyc",
                 "codyc.dev", "jane@x.org", "212-555-0101"):
        assert leak not in out, leak
    for kept in ("Stony Brook University", "3.85", "2027-05", "May 2027", "Algorithms", "Computer Science"):
        assert kept in out, kept
    assert "[name]" in out and "[email]" in out and "[phone]" in out and "[linkedin]" in out and "[github]" in out


def test_redact_without_profile_still_scrubs_patterns():
    out = privacy.redact("reach me at a.b@c.io or (516) 555-0123; GPA 3.9", None)
    assert "a.b@c.io" not in out and "555-0123" not in out and "3.9" in out


def test_first_name_whole_word_case_sensitive():
    out = privacy.redact("Al wrote Algorithms; also algae", {"first_name": "Al", "last_name": "Xu"})
    assert out.startswith("[name] wrote Algorithms; also algae")


def test_restore_name():
    assert privacy.restore("Sincerely,\n[name]", PROFILE) == "Sincerely,\nCody Chiwell"
    assert privacy.restore("Sincerely, [name]", {}) == "Sincerely, [name]"


def test_sensitive_questions():
    for q in ("Gender", "What are your pronouns?", "Race", "Ethnicity", "Are you Hispanic or Latino?",
              "Veteran status", "Do you have a disability?", "Sexual orientation", "Date of birth", "Age range",
              "Religion", "Marital status", "Do you identify as transgender?"):
        assert privacy.sensitive(q), q
    for q in ("Are you authorized to work in the US?", "GPA", "School", "Will you require sponsorship?",
              "Why this company?", "Page"):
        assert not privacy.sensitive(q), q


_JOB = {"title": "SWE Intern", "company": "Acme", "location": "NYC", "description": "Python. Contact hr@acme.com"}


def _sent(call) -> str:
    return " ".join(b["text"] for b in call["system"]) + " " + call["messages"][0]["content"]


def test_every_call_is_redacted(tmp_db):
    from app import ai
    from app.ai_models import FitScore
    from tests.fakeai import FakeClient
    tmp_db.save_profile(PROFILE)
    fake = FakeClient([FitScore(score=50, reason="ok", missing=[])])
    ai.score_fit(_JOB, RESUME, client=fake)
    sent = _sent(fake.calls[0])
    for leak in ("Cody", "Chiwell", "cody.c@example.edu", "631.555.0199", "github.com/codyc", "hr@acme.com"):
        assert leak not in sent, leak
    assert "Stony Brook University" in sent and "Python" in sent


def test_cover_letter_name_stays_local(tmp_db):
    from app import ai
    from app.ai_models import CoverLetter
    from tests.fakeai import FakeClient
    tmp_db.save_profile(PROFILE)
    fake = FakeClient([CoverLetter(text="Dear team,\n...\nSincerely,\n[name]")])
    out = ai.cover_letter(_JOB, RESUME, [], PROFILE, client=fake)
    assert "Cody" not in _sent(fake.calls[0])
    assert out.text.endswith("Sincerely,\nCody Chiwell")


def test_draft_answer_restores_name(tmp_db):
    from app import ai
    from app.ai_models import DraftAnswer
    from tests.fakeai import FakeClient
    tmp_db.save_profile(PROFILE)
    fake = FakeClient([DraftAnswer(text="I'm [name], a CS student.", used_experience_ids=[])])
    out = ai.draft_answer("Introduce yourself", _JOB, RESUME, [], client=fake)
    assert out.text == "I'm Cody Chiwell, a CS student."


def test_outline_hides_demographic_choice():
    from app.pagemap import MapControl, PageMap
    pm = PageMap(lines=[], controls={}, sig="s")
    line = pm.control_line(MapControl(id="c1", kind="select", label="Gender", options=["Male", "Female"],
                                      state="Female", filled=True))
    assert "now: Female" not in line and " filled" in line
    other = pm.control_line(MapControl(id="c2", kind="select", label="Degree", options=["BS"], state="BS", filled=True))
    assert "now: BS" in other


def test_rule_note_hides_demographic_answer(tmp_db):
    from app import readpage
    from app.answers import Lookup
    from app.filler import Field, FillPlan, PlanQuestion
    from app.readpage import RuleRef
    plan = FillPlan()
    q = PlanQuestion(Field(selector="#r", label="Race", field_type="select", required=True,
                           options=["Asian", "White"]), Lookup(None, "short", "Asian", True),
                     refs=[RuleRef("saved_answer", "1", "you")])
    plan.questions.append(q)
    note = readpage.notes_for(plan, {"#r": "c1"})["c1"]
    assert "Asian" not in note and "rule:" in note


def test_fix_field_hides_demographic_value(tmp_db):
    from app import ai
    from app.ai_models import FieldFix
    from tests.fakeai import FakeClient
    fake = FakeClient(default=FieldFix(fix="none", note="x"))
    ai.fix_field({"label": "Veteran status", "field_type": "text", "intended": "Not a protected veteran",
                  "current": "Not a protected veteran", "html": "<input>"}, client=fake)
    sent = fake.calls[0]["messages"][0]["content"]
    assert "Intended answer: [private]" in sent and "What it holds now: [private]" in sent
    assert "Not a protected veteran" not in sent


def test_demographic_picks_never_go_to_claude(tmp_db):
    from app import filler
    calls = []
    filler.set_choice_picker(lambda *a, **k: calls.append(a) or "Decline")
    try:
        filler.ai_pick("Do you have a disability?", "No", ["Yes", "No, I don't", "Decline"])
        assert calls == []
        filler.ai_pick("Degree", "B.S.", ["Bachelor's", "Master's"])
        assert len(calls) == 1
    finally:
        filler.set_choice_picker(None)


def test_grader_told_placeholders_are_the_candidates_details(tmp_db):
    from app import ai
    from app.ai_models import AnswerGrade
    from tests.fakeai import FakeClient
    tmp_db.save_profile(PROFILE)
    fake = FakeClient([AnswerGrade(grade="A", works="ok", fixes=[], flags=[])])
    ai.grade_answer("Cover letter", "Dear team,\n...\nSincerely,\nCody Chiwell", _JOB, client=fake)
    call = fake.calls[0]
    assert "Cody" not in _sent(call)  # the name still stays local
    instr = call["system"][0]["text"]
    assert "[name]" in instr and "not a placeholder" in instr.lower()


def test_grade_feedback_shows_real_name(tmp_db):
    from app import ai
    from app.ai_models import AnswerGrade, ToneFlag
    from tests.fakeai import FakeClient
    tmp_db.save_profile(PROFILE)
    fake = FakeClient([AnswerGrade(grade="B", works="Signed by [name].", fixes=["Cut the line before [name]."],
                                   flags=[ToneFlag(line="Best, [name]", tell="stiff", rewrite="Thanks, [name]")])])
    out = ai.grade_answer("Cover letter", "Best, Cody Chiwell", _JOB, client=fake)
    assert "[name]" not in out.model_dump_json()
    assert out.works == "Signed by Cody Chiwell." and out.flags[0].line == "Best, Cody Chiwell"
