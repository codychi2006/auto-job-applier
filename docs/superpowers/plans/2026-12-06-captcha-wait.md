# CAPTCHA Wait Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pauses caused by a CAPTCHA wait for C and resume automatically.
**Architecture:** Detection in `filler`, waiting/resume in `Run` worker loop, message in `review_form.html`.
**Tech Stack:** Python, Playwright, pytest.
**Spec:** `docs/superpowers/specs/2026-12-06-captcha-wait-design.md`

## Global Constraints
- Never interact with the CAPTCHA. `CAPTCHA_WAIT_S = 900`, `CAPTCHA_POLL_S = 2`.
- Copy: `CAPTCHA_WAIT = "Solve the CAPTCHA in the browser window; the app carries on by itself once it's gone."`

## Review Focus
- Invisible reCAPTCHA badge on a normal page → not a CAPTCHA (Task 1).
- CAPTCHA still there after 15 min → normal pause with Continue (Task 2).
- Session without captcha support (fakes) → old behavior (Task 2).
- C drops the form while waiting → no resume (Task 2).

### Task 1: detection (browser)
Files: `app/filler.py`, fixtures `tests/fixtures/forms/captcha.html`, `captcha_badge.html`; `tests/test_captcha.py`.
Produces: `has_captcha(page) -> bool`; `BrowserSession.captcha_shown(job_id) -> bool`, `show_tab(job_id) -> None`.
- [ ] Tests: hcaptcha-like visible iframe → True; tiny badge iframe → False; removing the iframe → False.
- [ ] FAIL → implement → PASS → commit.

### Task 2: wait and resume (runner) + Review copy
Files: `app/runner.py`, `app/templates/review_form.html`; `tests/test_captcha.py`.
- [ ] Tests: unexpected page with CAPTCHA → state `captcha`, tab shown; CAPTCHA gone → resumes and finishes; timeout (monkeypatched `CAPTCHA_WAIT_S=0`) → error with Continue; open with no form + CAPTCHA → resumes via open with `_continue`; dropped slot isn't resumed; Review shows CAPTCHA_WAIT.
- [ ] FAIL → implement → PASS → full suite → commit.
