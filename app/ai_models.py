"""Structured-output schemas for every Claude call."""
from typing import Literal

from pydantic import BaseModel, Field


class FitScore(BaseModel):
    score: int = Field(ge=0, le=100)
    reason: str
    missing: list[str]


class BatchItem(BaseModel):
    job_id: int
    score: int = Field(ge=0, le=100)
    reason: str
    missing: list[str]
    interest: int | None = Field(default=None, ge=0, le=100)
    interest_reason: str | None = None


class BatchScores(BaseModel):
    items: list[BatchItem]


class ResumeSummary(BaseModel):
    summary: str


class Cut(BaseModel):
    bullet: str
    reason: str


class Replace(BaseModel):
    old: str
    new: str
    reason: str


class Add(BaseModel):
    experience_id: int | None
    text: str
    where: str
    reason: str


class Grow(BaseModel):
    action: str
    why: str
    effort: Literal["hours", "days", "weeks"]


class ResumeFeedback(BaseModel):
    summary: str
    cut: list[Cut]
    replace: list[Replace]
    add: list[Add]
    grow: list[Grow]


class ConnectionCheck(BaseModel):
    ok: bool


class CoverLetter(BaseModel):
    text: str


class ExperienceDraft(BaseModel):
    kind: Literal["work", "project", "education", "leadership", "skill"]
    title: str
    org: str
    start: str
    end: str
    bullets: list[str]
    skills: list[str]
    degree: str = ""          # education: "B.S.", "Bachelor of Science"
    field_of_study: str = ""  # education: "Computer Science"
    gpa: str = ""             # education, only when the resume shows one
    location: str = ""        # work: "New York, NY"


class ExtractedLibrary(BaseModel):
    items: list[ExperienceDraft]


class QuestionMatch(BaseModel):
    match_id: int | None


class QuestionKind(BaseModel):
    kind: Literal["short", "writing"]


class DraftAnswer(BaseModel):
    text: str
    used_experience_ids: list[int]


class ToneFlag(BaseModel):
    line: str
    tell: str
    rewrite: str


class AiTone(BaseModel):
    level: Literal["low", "medium", "high"]
    why: str
    flags: list[ToneFlag]


class AnswerGrade(BaseModel):
    grade: Literal["A", "B", "C", "D", "F"]
    works: str              # one line on what already works
    fixes: list[str]        # specific changes, most important first (at most 3 are kept)
    flags: list[ToneFlag]   # lines that sound generic or AI-written, quoted exactly, with a rewrite


class ChoicePick(BaseModel):
    choice: str | None


class FieldMeaning(BaseModel):
    question: str
    kind: Literal["short", "writing"]
    is_question: bool = True
    answer_type: Literal["yes_no", "choice", "search", "date", "number", "text", "writing"] = "text"


class PageFill(BaseModel):
    input: str        # the box's label, exactly as in the page summary
    profile_key: str  # which Profile detail goes in it


class PageVerdict(BaseModel):
    """What an application page the app doesn't recognize is, and what to do on it."""
    kind: Literal["sign_in", "create_account", "email_step", "continue", "verification", "confirmation", "error",
                  "other"]
    action: Literal["click", "sign_in", "create_account", "enter_code", "open_link", "ask"]
    button: str | None = None
    note: str
    fills: list[PageFill] = []
    code_input: str | None = None  # enter_code: the box the emailed code goes in


class MissedQuestion(BaseModel):
    question: str
    required: bool


class PageStep(BaseModel):
    """One thing to do on an application page, as C asked."""
    do: Literal["click", "type", "tick", "choose", "upload_resume"]
    target: str = ""                # button text, box label or question, exactly as in the page summary
    value: str | None = None        # what to type or choose (type / choose)
    profile_key: str | None = None  # type this Profile detail instead of a literal value


class PageSteps(BaseModel):
    """C's instruction for a page, as steps the app can check and repeat."""
    steps: list[PageStep]
    note: str  # one short line: what these steps do


class FieldFix(BaseModel):
    """How to get a value into a form field that didn't take it, from the app's fixed list of safe fixes."""
    fix: Literal["format", "digits", "type_keys", "type_enter", "type_pick_first", "click_label", "none"]
    pattern: str = ""  # format: e.g. "MM/YYYY" (tokens MMMM MMM MM M DD D YYYY YY); digits: e.g. "(XXX) XXX-XXXX"
    text: str = ""     # type_pick_first: a shorter word to search with ("" = the answer)
    note: str = ""


class ReadItem(BaseModel):
    """One question on the page and what goes in its control(s)."""
    question: str
    controls: list[str]
    do: Literal["type", "choose", "tick", "press", "skip", "ask"]
    value: str | None = None
    profile_key: str | None = None
    source: Literal["rule", "profile", "saved", "resume", "guess", "essay"]
    required: bool = False
    note: str = ""


class Disagree(BaseModel):
    """Claude thinks a rule's answer is wrong for this question."""
    control: str
    about: Literal["match", "value"]
    better: str
    better_kind: Literal["value", "profile_key", "skip", "reading"]
    scope: Literal["this_question_on_site", "this_question_everywhere"]
    reason: str


class PageRead(BaseModel):
    """Claude's reading of a whole application page."""
    items: list[ReadItem]
    disagree: list[Disagree]
# ---- C had Claude fix a learned rule (rulefix) ----
class QuestionRuleFix(BaseModel):
    """A question the scan missed on a site, as C corrected it."""
    question: str   # its wording, as the site shows it
    required: bool
    note: str = ""


class ReadingFix(BaseModel):
    """How the app reads an odd field label, as C corrected it."""
    is_question: bool  # False: helper or placeholder text, nothing to answer
    question: str = ""  # the plain question (is_question)
    answer_type: Literal["yes_no", "choice", "search", "date", "number", "text", "writing"] = "text"
    note: str = ""


class QuestionMatchFix(BaseModel):
    """Which saved question a new wording asks the same thing as, as C corrected it."""
    question_id: int | None  # one of the listed ids; None: none of them
    note: str = ""


class ChoiceFix(BaseModel):
    """Which of a form's choices an answer means, as C corrected it."""
    choice: str | None  # exactly one of the listed choices; None: none fits (C picks)
    note: str = ""


# ---- Diagnose and fix: Claude Code's verdict on one failed run (autofix) ----
class FixVerdict(BaseModel):
    """What Claude Code found and did about one failure."""
    kind: Literal["code_bug", "not_a_bug", "unsure"]
    summary: str  # plain words for C, who isn't a programmer
    cause: str = ""  # the root cause, for the PR
    commit_message: str = ""  # code_bug: one-line subject, then a short body
    pr_title: str = ""
    pr_body: str = ""  # root cause, the fix, the test that proves it; nothing personal from the evidence
