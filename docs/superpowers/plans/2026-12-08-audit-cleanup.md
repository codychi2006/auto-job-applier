# Audit cleanup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove features the human-style filling made redundant, merge overlapping ones, and fix wording that is wrong since auto-Submit (audit items 1 to 9; C picked "All of them").

**Architecture:** Small, separate changes to `app/runner.py`, `app/main.py`, `app/rules.py`, `app/filler.py`, `app/ai.py` and the Review, Profile and Jobs templates. No new tables; the unused `checked_pages` table is no longer created.

**Tech Stack:** Python, FastAPI, Jinja2, Playwright, pytest.

**Spec:** the audit in the project thread "Audit outdated and overlapping features" (items 1 to 9).

## Global Constraints

- Never press Submit except through the existing trusted-job path.
- What C told Claude ("told") or what the app learned from C ("you") is never forgotten by Try again.
- Plain wording on pages, no em-dashes.

## Review Focus

- Try again on a job whose run has ended (app restarted): it must still work, and a note for Claude must still be used.
- Try again with a note while the job's tab still shows the stuck page: the note runs on that page, not after reopening.
- Try again on a job-page with no form: Claude gets a look instead of the same "no form" stop.
- A job submitted by the app: Review must not offer "I submitted it" or say "press Submit".
- Old databases that still hold a `checked_pages` table keep working.

---

### Task 1: Remove the old missed-questions check (item 1 and 2)

**Files:** `app/runner.py`, `app/ai.py`, `app/ai_models.py`, `app/rules.py`, `app/db.py`, `app/filler.py` (`page_text`), `app/main.py`, `app/templates/profile.html`, `app/templates/review_form.html`; tests `tests/test_missed_questions.py` (deleted), `tests/test_rules.py`, `tests/test_web.py`.

**Interfaces:** Produces `rules.read_pages() -> list[dict]` (host, pages, last) and `rules.forget_read(host: str) -> None`; route `POST /learned/forget-read` (form `host`).

- [ ] Test: Profile lists "Pages Claude has read" with the host from `rules.mark_read`, and Forget removes them so `rules.read_page_known` is False.
- [ ] Test: `_plan` never calls `page_text` (a session with `page_text` but no `page_map` gets no missed-questions call).
- [ ] Remove `_check_missed`, `check_missed`, `_checks_missed`, `ai.missed_questions`, `MissedQuestions`, `MISSED_INSTRUCTIONS`, `rules.page_sig/page_checked/mark_checked/checked_pages/forget_checked`, `/learned/forget-checked`, `filler.page_text` and `slot.learned`.
- [ ] Run tests, commit.

### Task 2: Remove "Save page for debugging" (item 3)

- [ ] Test: Review form has no "Save page for debugging" button; `POST /review/{id}/snapshot` is 404/405.
- [ ] Remove the route, the button and `BrowserSession.debug_snapshot`. Commit.

### Task 3: Try again with Claude (items 4 and 5)

**Interfaces:** `POST /later/{job_id}/retry` takes optional form `text`. `Run.retry(job_id, text) ` is not added; main decides:
- slot in state `error` and text given: `run.tell(job_id, text)` (tab as it is).
- else: reopen from the link with `job["_claude"] = True` and `job["_tell"] = text`.

Runner: `_FAILED_AT[job_id] = (host, fp)` recorded in `_fail` when the tab can be read. On an `_claude` open: forget the page pattern at `_FAILED_AT` when its source is `"claude"`; a page with no form goes to `_resolve(..., "unknown", [])` (Claude's look) before pausing with NO_FORM. `slot.pending_tell` is run with `tell` the first time the job stops for C.

- [ ] Tests: (a) retry forgets a Claude-made pattern for the failed page and keeps a "told" one; (b) retry on a no-form page asks Claude (assist) instead of stopping; (c) retry with a note after the run lost the slot runs the note when the job stops; (d) retry with a note on an error slot calls tell right away.
- [ ] Review "For later": one form per job with an optional note box and "Try again with Claude"; the separate "Tell Claude what to do" link is removed. Commit.

### Task 4: Queue best jobs from the Jobs page (item 6)

**Interfaces:** `POST /queue/best` with `min_score` (default saved `quick_min_score` or 70) and `batch`; queues every eligible job at that score or higher (`quick_queue`), joining a running run like `/queue`.

- [ ] Tests: queues only new/saved, non-manual, scored ≥ min jobs, best first; `/quick` is gone and the nav has no Quick lane link.
- [ ] Remove `quick.html`, `/quick`, `/quick/start`. Commit.

### Task 5: Wording after auto-Submit and Check this page again (items 7, 8, 9)

- [ ] Tests: a done slot whose job is Applied shows the Submitted note, no "I submitted it" button and no "press Submit there", on the form and in the Review list; a done slot not submitted keeps both.
- [ ] Change Review's "Nothing is submitted…" line, the Queue button title and README to say trusted jobs are submitted for you (Profile switch).
- [ ] "Check this page again" title: says Claude reads the whole page again (and re-reads each question) when nothing changed. Commit.
