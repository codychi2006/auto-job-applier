# Missed-questions check Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Claude compares each prepared page's text with the fields the app found and flags missed questions on
Review and the finished card; such pages never auto-continue.

**Architecture:** `filler.question_text` reads the form's visible text; `ai.missed_questions` returns a
`MissedQuestions` list; `Run._plan` runs it in the lookup pool and stores it on the slot; templates show it.

**Tech Stack:** Python, Playwright, Pydantic, Jinja, pytest.

**Spec:** `docs/superpowers/specs/2026-12-06-missed-questions-check-design.md`

## Global Constraints
- Page text capped at 8,000 characters; never reads input values.
- No Claude (no-AI run, AIStop, any error) means no check and no flags; the run is never blocked by it.

## Review Focus
- Session without `page_text` (old fakes, other session types): check skipped, page proceeds as before.
- Claude raises AIStop: notice set, run continues without Claude.
- Page with zero pending questions (all profile-known): check still runs before prefill.
- Multi-page: `missed_all` keeps earlier pages' questions for the finished card.
- Claude returns a question equal to a found label: dropped (case-insensitive).

---

### Task 1: Claude call + page text
**Files:** `app/ai_models.py`, `app/ai.py`, `app/filler.py`; Test: `tests/test_missed_questions.py`
**Produces:** `MissedQuestion(question: str, required: bool)`, `MissedQuestions(questions: list[MissedQuestion])`;
`ai.missed_questions(page_text: str, found: list[tuple[str, str]], client=None) -> MissedQuestions`;
`filler.question_text(page) -> str`; `BrowserSession.page_text(job_id) -> str`.
- [ ] Test `test_missed_questions_sends_text_and_found`: FakeClient returns a MissedQuestions; assert result
  returned and the user message contains the page text and each found label.
- [ ] Test `test_question_text_reads_form_text` (Playwright, `page.set_content`): form text returned, input
  values absent, length ≤ 8000.
- [ ] Implement, run, commit.

### Task 2: Run stores and uses the check
**Files:** `app/runner.py`; Test: `tests/test_missed_questions.py`
**Consumes:** Task 1. **Produces:** `Slot.missed: list`, `Slot.missed_all: list`, module attr
`runner.missed_questions = ai.missed_questions`, `Run(check_missed: bool = False)` (main passes True when AI is on).
- [ ] Tests: flagged question on `slot.missed`; `_can_continue` false with trusted answers when missed;
  session without `page_text` → no call; AIStop → notice, state ready; found-label duplicate dropped;
  missed_all carries into the done note.
- [ ] Implement, run, commit.

### Task 3: Review and finished card
**Files:** `app/templates/review_form.html`, `app/main.py` (pass `check_missed`); Test: `tests/test_web.py`-style
render check in `tests/test_missed_questions.py`.
- [ ] Red card lists `slot.missed` on Review; done card lists `slot.missed_all`.
- [ ] Full suite passes; commit; PR.

### Task 4: Learn misses per site (added after C's follow-up)
**Files:** `app/db.py` (`question_rules`, `save_question_rule`, `question_rules(host=None)`, `forget_question_rule`),
`app/filler.py` (`LOCATE_JS`, `locate_fields`, `with_remembered`, `buttons` type, `BrowserSession.locate_question
-> str | None` host), `app/runner.py` (`Run.check_missed(job_id)`, `Slot.learned`), Review and Profile templates.
- [ ] Tests: rules round trip; locate finds a Yes/No button question and an unlabelled input; remembered rules
  add a `buttons` field and relabel the input, and filling clicks "No" / types the text; located misses are
  saved, unlocated ones aren't; `check_missed` re-runs; Profile lists and forgets rules.
