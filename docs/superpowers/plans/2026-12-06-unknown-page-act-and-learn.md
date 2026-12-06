# Unknown Pages Act and Learn Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Unknown pages get handled (fill from Profile, click, sign in, create account); C's own handling is recorded and replayed.
**Architecture:** Extend `PageVerdict`, `page_patterns`, `filler.act_on_page`, `Run._assist`; add a per-tab recorder in `BrowserSession` used by `Run._fail` (unexpected page) and `Run._open` (Continue).
**Tech Stack:** Python, Playwright, pydantic, SQLite.
**Spec:** `docs/superpowers/specs/2026-12-06-unknown-page-act-and-learn-design.md`

## Global Constraints
- Never press a control where `filler.is_final_text` is true; never fill/record a `password` input.
- Claude receives labels and Profile keys only, never values.
- "ask" verdicts are never saved.

## Review Focus
- Profile key Claude names is empty for C → ask, nothing typed (Task 2).
- Recorded click on Submit → nothing saved (Task 3).
- C typed a value that matches no Profile key → that box left out, pattern still saved with the click (Task 3).
- Remembered pattern whose fill label is gone from the page → treated as unsafe, forgotten, pause (Task 2).
- create_account when the app already made an account for that host → uses sign_in (Task 2).

### Task 1: schema, verdict, act with fills (browser)
Files: `app/ai_models.py`, `app/ai.py`, `app/db.py`, `app/filler.py`, fixture `tests/fixtures/forms/email_gate2.html`, tests in `tests/test_unknown_pages.py`.
Produces: `PageFill(input, profile_key)`; `PageVerdict.action` adds `create_account`, `fills: list[PageFill] = []`; `classify_page(snap, profile_keys: list[str], client=None)`; `save_page_pattern(..., fills=None, source="claude")`, pattern dict has `fills` (list) and `source`; `BrowserSession.act_on_page(job_id, action, button=None, fills=(), on_create=None)`.
- [ ] Tests: act fills Email then clicks "Begin" → next page fields; password-type fill refused (ValueError); prompt lists profile keys not values; pattern round trip with fills.
- [ ] FAIL → implement → PASS → commit.

### Task 2: runner acts on fills / create_account, no ask memory
Files: `app/runner.py`; tests.
- [ ] Tests: Claude fill+click acts with Profile values; empty profile value → pause, nothing done; fill label not on page → pause; create_account calls act with on_create; existing account → sign_in; ask not saved; remembered pattern with fills replays.
- [ ] FAIL → implement → PASS → commit.

### Task 3: recorder and learning on Continue
Files: `app/filler.py` (`watch_page`, `recorded`), `app/runner.py` (`_PAUSED`, learn in `_open`), `app/main.py`/`profile.html` display; tests incl. fixture recorder test.
Produces: `BrowserSession.watch_page(job_id) -> None`, `BrowserSession.recorded(job_id) -> list[dict]` events `{"type":"click","text"}` / `{"type":"input","label","input_type","value"}`; `runner.learn_from(snap, events, profile) -> dict | None`.
- [ ] Tests: learn_from maps typed email to `email`, drops password, ignores Submit click, requires a click on the paused page; password page → sign_in; browser fixture records click + typed value; runner pause calls watch_page and Continue saves pattern with source "you".
- [ ] FAIL → implement → PASS → full suite → commit.
