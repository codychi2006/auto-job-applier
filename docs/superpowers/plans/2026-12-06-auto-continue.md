# Save and Continue on its own Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pages whose required questions all have trusted answers are saved and continued without a Review stop.

**Architecture:** `Run._prefill` checks the page with `Run._can_continue(slot)`; if true it records the page in
`slot.auto_pages` and calls `save_review(job_id, {})`, which clears unconfirmed prefills, fills, and queues Next.

**Tech Stack:** Python, FastAPI/Jinja, pytest.

**Spec:** docs/superpowers/specs/2026-12-06-auto-continue-design.md

## Global Constraints
- Trusted = `lookup.auto` with an answer, or profile (`plan.known`). Never click Submit.
- No changes to `app/filler.py`.

## Review Focus
- Required writing question with a previous answer: must stop (writing answers are never auto).
- Optional question with an unconfirmed saved answer: page moves on and the guess is cleared.
- Prefill problem on an otherwise answerable page: must stop and show the problem.
- Required unlabelled field: must stop.
- C pressing Save while the auto-save runs: second save gets NotReady, no double fill.

---

### Task 1: Auto-continue in the runner

**Files:** Modify `app/runner.py` (Slot, `_prefill`, new `_can_continue`, snapshot); Test `tests/test_auto_continue.py`

- [ ] Tests (using `tests.test_runner` helpers and `test_multipage.Pages`):
  - `test_trusted_page_moves_on_without_review`: COLOR required with auto answer, steps `[("next",[required WHY]), ("final",[])]` → slot reaches page 2 "ready", `auto_pages == [1]`, fake.filled has one entry for page 1.
  - `test_required_unconfirmed_answer_stops`: COLOR required with 1 confirmation → stays "ready" on page 1.
  - `test_optional_guess_cleared_then_moves_on`: required auto COLOR + optional WHY with a previous answer → moves on, WHY cleared.
  - `test_prefill_problem_stops`: fake prefill returns a problem → stays "ready".
  - `test_all_pages_trusted_ends_at_final`: every page trusted → "done" with FINAL_PAGE note, `auto_pages == [1, 2]`.
- [ ] Run, see them fail.
- [ ] Implement `Slot.auto_pages: list`, `Run._can_continue(slot) -> bool`, call from `_prefill` after "ready"; expose `auto_pages` in `snapshot()`.
- [ ] Run, see them pass. Commit.

### Task 2: Review page note

**Files:** Modify `app/templates/review_form.html`; Test `tests/test_auto_continue.py`

- [ ] Test `test_review_page_lists_auto_pages` via the web client: text "Pages 1 were filled" → wording "Page 1 was filled and saved automatically" / "Pages 1, 2 were …".
- [ ] Implement the line under the header. Run tests. Commit.
