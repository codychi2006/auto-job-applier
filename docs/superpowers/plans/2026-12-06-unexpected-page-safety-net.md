# Unexpected Page Safety Net Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An application is only marked done when the Submit-only page (or the one-page form itself) is seen; any other dead end pauses on Review.

**Architecture:** `filler.next_page` gains an `"unknown"` outcome for pages with no Next, no Submit and no application form; `Run._next` turns it into an error with a Continue-able message.

**Tech Stack:** Python, Playwright (headless Chromium), pytest.

**Spec:** `docs/superpowers/specs/2026-12-06-unexpected-page-safety-net-design.md`

## Global Constraints
- Never click Submit; never type a password.
- `UNEXPECTED_PAGE` copy, verbatim: "Needs you: the app reached a page it doesn't recognize (for example a sign-in or an email step), so it stopped instead of marking this done. Finish that step in the app's browser tab, then press Continue."
- `"next"`, `"final"`, `"stuck"` behave as before.

## Review Focus
- Page unreadable mid-navigation (`_next_info` returns None) → `"unknown"`, not done. Test in Task 1.
- One-page Greenhouse form still finishes (`"final"` or `"none"`). Existing test `test_one_page_form_with_submit_is_final`.
- Page that changed after a Next click and shows only a "Sign in" button with no fields → still `"stuck"` (error) as today; covered by existing loop.
- Continue after an unexpected page resumes from the tab (existing `/jobs/{id}/continue`). Test in Task 2 checks the message mentions Continue.
- A session without `next_page` (fake) still returns `"none"` → done. Existing behavior, unchanged.

---

### Task 1: `filler.next_page` returns "unknown"

**Files:**
- Create: `tests/fixtures/forms/email_gate.html` (name field + Next; Next shows a page with only an email box and a "Sign in" button)
- Modify: `app/filler.py` `next_page`
- Test: `tests/test_multipage.py`

**Interfaces:**
- Produces: `next_page(page, ...) -> (outcome, page, fields)` where outcome ∈ `"next" | "final" | "none" | "stuck" | "unknown"`; `"none"` only when `looks_like_application(scan_form_anywhere(page))`.

- [ ] Step 1: tests `test_unrecognized_page_is_unknown` (open email_gate.html, `next_page` → `"next"` with `["Email"]`, then `next_page` → `"unknown"`), `test_no_buttons_no_form_is_unknown` (unit: monkeypatch `_next_info` → None → `"unknown"`).
- [ ] Step 2: run, expect FAIL.
- [ ] Step 3: implement: at the two early returns, `"final"` stays; otherwise return `"none"` if the page's current fields look like an application, else `"unknown"`.
- [ ] Step 4: run `pytest tests/test_multipage.py -v`, expect PASS.
- [ ] Step 5: commit.

### Task 2: runner pauses on "unknown"

**Files:**
- Modify: `app/runner.py` (`UNEXPECTED_PAGE`, `_next`), docstring of `BrowserSession.next_page`
- Test: `tests/test_multipage.py`

**Interfaces:**
- Consumes: outcome `"unknown"` from Task 1.
- Produces: `runner.UNEXPECTED_PAGE: str`.

- [ ] Step 1: test `test_runner_unexpected_page_never_done`: `Pages([("unknown", [])], fields=[COLOR])`, save review, wait for `prep_error == runner.UNEXPECTED_PAGE`; assert state is `"error"`, not `"done"`, and `"Continue" in runner.UNEXPECTED_PAGE`.
- [ ] Step 2: run, expect FAIL.
- [ ] Step 3: in `_next`, `if outcome == "unknown": return self._fail(slot, UNEXPECTED_PAGE)`.
- [ ] Step 4: run full suite `pytest -q`, expect PASS.
- [ ] Step 5: commit.
