# Update Postings: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** An "Update postings" button refreshes stored jobs, marks closed ones and adds new ones.
**Architecture:** `finder.run_update` reconciles fetched groups with the DB, using the `db.update_posting` and `db.close_jobs` helpers. `list_jobs`, scoring and the quick queue skip closed jobs.
**Tech Stack:** existing. **Spec:** `docs/superpowers/specs/2026-12-05-update-postings-design.md`

## Global Constraints
- A failed or empty group closes nothing. A job is never fetched from a blocked site.
- Applied, interviewing and offer jobs are never hidden.
- Find is unchanged.

## Review Focus
1. **A source errors out.** None of its jobs close.
2. **A company board returns 0 jobs.** Nothing closes.
3. **A job's description changed after scoring.** Its score is cleared, so it is re-scored.
4. **A closed job reappears.** It is reopened.
5. **An applied job's posting closed.** It is still shown, with a note.

### Task 1: Update postings end to end
**Files:** `app/db.py`, `app/finder.py`, `app/ai.py`, `app/main.py`, `app/templates/jobs.html`, `app/templates/job.html`, test `tests/test_update_postings.py`

**Interfaces:**
- `db.update_posting(source, external_id, job: dict) -> str | None`: returns "updated", "reopened", "same", or None when the job isn't stored.
- `db.close_jobs(source, keep_ids: set[str]) -> int`
- `db.list_jobs(..., show_closed=False)`
- `finder.run_update(...) -> {"updated", "closed", "reopened", "new", "per_source"}`

- [ ] **Step 1: Write failing tests:**
  - `test_changed_posting_updates_and_clears_score`
  - `test_missing_posting_closes`
  - `test_failed_source_closes_nothing`
  - `test_empty_group_closes_nothing`
  - `test_closed_job_reopens`
  - `test_closed_hidden_but_applied_shown`
  - `test_closed_skipped_by_scoring_and_quick_queue`
  - `test_uncovered_pasted_job_404_closes_and_blocked_not_fetched`
  - `test_update_button_route`
  - `test_find_unchanged_does_not_update_existing`
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat: update postings: refresh details, close removed jobs`.
