# "Fill this step" on human-style filling Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The on-site toolbar's "Fill this step" fills rules first, then Claude's page read, then follow-ups, and
flags Claude's guesses in the tab.

**Architecture:** `app/onsite.py` calls the PR 56 pieces (`pagemap`, `readpage`, `ai.read_page`, `rules`)
from its worker thread. `OnsiteAssistant` gets a `reader` (default `ai.read_page`) and `drafter` (default
`ai.draft_answer`) so tests use fakes. No runner changes.

**Tech Stack:** Python, Playwright (sync), pytest.

**Spec:** `docs/superpowers/specs/2026-12-08-onsite-human-style-design.md`

## Global Constraints
- Never press Next/Submit; never type over C's text (`step_values`).
- Any Claude failure: the plan stays as the rules made it. `AIStop` turns reads off for the assistant's lifetime.
- Contact values never go to Claude (`ai.read_page` already sends keys only).
- At most `readpage.MAX_ROUNDS` (3) follow-up rounds.

## Review Focus
- Claude off (reader raises): status text and fills identical to today → `test_fill_without_claude_is_unchanged`.
- A page Claude already read in full, with every question answered: no read → `test_known_page_is_not_read`.
- Guess value C keeps and clicks Next: recorded as a new saved answer → `test_next_saves_confirmed_guess`.
- Second "Fill this step" on a step with C's edits to a guessed field: C's text stays → covered by `step_values`.
- Follow-ups that keep appearing: stop after 3 rounds with a message → `test_followups_stop_after_three_rounds`.

---

### Task 1: Pure helpers in onsite.py
**Files:** Modify `app/onsite.py`; Test `tests/test_onsite.py`
**Produces:**
- `apply_exceptions(host: str, plan, profile: dict) -> None` — Profile fields and questions with a
  `rules.exception_for(host, text)` get the exception's answer (skip → not a question), refs `exception`.
- `flag_notes(plan) -> dict[selector, str]` — guess_note / claude_note / changed_rule ("Claude changed a rule: …").
- `highlight_selectors(plan)` excludes flagged selectors (they get the orange mark instead).
- `learn_step` forgets the site's exceptions for a question whose answer C changed when it had an `exception` ref or
  `changed_rule` (StepState gets `host: str = ""`).

- [ ] Tests: `test_apply_exceptions_answers_question_and_profile_field`, `test_flag_notes`,
  `test_learn_changed_exception_answer_forgets_it`. Run, see fail, implement, pass, commit.

### Task 2: Claude's read and follow-ups in `_fill`
**Files:** Modify `app/onsite.py`, `app/filler.py` (`mark_flagged(page, notes)` orange outline + title);
Test `tests/test_onsite_browser.py` (real Chromium, fake reader).
- `OnsiteAssistant.__init__(..., reader=None, drafter=None)`; `_read(page, plan, fields, job_id, host, new_only=None)
  -> readpage.Merge | None` maps the page through `session.call`, calls the reader on the worker thread, merges,
  drafts essays, `mark_read` when nothing was guessed/doubted/changed/refused.
- After `put`, up to 3 rounds: re-map, new control ids → `_read(new_only=…)` → fill the new values.
- Status: `Filled N. G are Claude's guesses (orange): check them. M need you (yellow). Click Next yourself; your answers are remembered.`

- [ ] Tests (fixture `easy_apply_aria.html`: the step plus a div ARIA radio group the scan misses and a follow-up
  box revealed when it's set): `test_claude_fills_missed_question_and_flags_guess`,
  `test_followup_question_is_read_and_filled`, `test_fill_without_claude_is_unchanged`, `test_known_page_is_not_read`,
  `test_next_saves_confirmed_guess`, `test_followups_stop_after_three_rounds` (unit, fake session). Commit.

### Task 3: Docs and full suite
- [ ] README line on the toolbar; run the whole suite; commit; push; PR.
