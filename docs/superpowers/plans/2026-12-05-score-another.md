# Score Another N: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** A "Score another N" button scores the next cap-many unscored jobs in the filter, past the per-filter cap.
**Architecture:** An `extra` flag on `ai.score_filtered`; a `/score-more` route; a button in `jobs.html`.
**Tech Stack:** existing. **Spec:** `docs/superpowers/specs/2026-12-05-score-another-design.md`

## Global Constraints
- The normal Score button and Find keep cap − n. Only `/score-more` passes `extra=True`.
- Each click scores at most `score_cap()` jobs, best pre-score first.

## Review Focus
1. **Filter at cap with 60 unscored matches.** Score another scores exactly cap more.
2. **No unscored matches left.** No Claude call, and a plain message.
3. **Cap 0.** Nothing is scored, and the message says so.

### Task 1: Score another N
**Files:** `app/ai.py`, `app/main.py`, `app/templates/jobs.html`, test `tests/test_filtered_scoring.py`
- [ ] **Step 1: Write failing tests:**
  - `test_score_more_goes_past_cap`
  - `test_score_more_nothing_left_no_call`
  - `test_score_more_cap_zero`
  - `test_score_more_route_passes_extra`
  - `test_job_list_shows_score_another_button`
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement** `extra` and the route and button.
- [ ] **Step 4: Run** the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat: score another N past the filter cap`.
