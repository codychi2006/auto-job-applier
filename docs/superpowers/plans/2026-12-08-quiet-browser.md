# Quiet Browser Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The app's Chrome window starts minimized and never comes forward by itself; Review offers Show tab.

**Architecture:** Launcher adds `--start-minimized`; `bring_to_front` is removed from automatic paths; a new
`BrowserSession.show_tab` restores the window via CDP then fronts the tab, reached from `POST /review/{id}/show`.

**Tech Stack:** Python, Playwright sync API, FastAPI, Jinja2, pytest.

**Spec:** `docs/superpowers/specs/2026-12-07-quiet-browser-design.md`

## Global Constraints
- Browser stays headful (no headless). Filling must not depend on the tab being in front.
- Only C's own actions (Show tab, opening LinkedIn/Handshake) bring the window forward.

## Review Focus
- Show tab when the tab was closed: redirect back to Review with an error, not a 500.
- Show tab when CDP window restore fails (e.g. non-Chromium): still fronts the tab (best effort).
- CAPTCHA pause no longer fronts the tab but still waits and resumes (existing captcha tests keep passing).
- Show tab when no run exists / job not in run: still works, since it only needs the tab.

---

### Task 1: Minimized launch, no automatic fronting, restoring show_tab

**Files:** Modify `app/filler.py` (`_default_launcher`, `open_site`, `open_job`, `fill_job`, `show_tab`),
`app/runner.py` (`Run._pause`). Test: `tests/test_quiet_browser.py`.

**Interfaces — Produces:** `filler.MINIMIZED_ARGS = ["--start-minimized"]`; `filler._restore_window(page) -> None`
(best effort, never raises); `BrowserSession.show_tab(job_id) -> None` (restore + bring_to_front; raises
RuntimeError(TAB_CLOSED) when the tab is gone).

- [ ] Write failing tests: `test_launcher_starts_minimized` (fake `p.chromium.launch_persistent_context` records
  kwargs; every attempt has `args == MINIMIZED_ARGS`); `test_pause_on_captcha_does_not_show_tab` (Captcha fake from
  test_captcha: after reaching state `captcha`, `fake.shown == []`); `test_fill_does_not_bring_to_front` (real
  headless session, spy on `page.bring_to_front` via a page subclass is impractical → instead grep-free: patch
  `filler.fill` to no-op, wrap the page in a proxy counting `bring_to_front`; assert 0);
  `test_show_tab_restores_then_fronts` (fake page whose `context.new_cdp_session` records CDP calls: expects
  `Browser.getWindowForTarget` then `Browser.setWindowBounds` with `{"windowState": "normal"}`, then
  `bring_to_front`); `test_show_tab_fronts_even_if_restore_fails` (CDP raises).
- [ ] Run, see them fail.
- [ ] Implement; update `CAPTCHA_WAIT` copy to "Solve the CAPTCHA in the browser window (press Show tab); the app
  carries on by itself once it's gone." so the existing review test still matches.
- [ ] Run new tests + `tests/test_captcha.py`; pass. Commit.

### Task 2: Show tab route and buttons

**Files:** Modify `app/main.py` (new route), `app/templates/review_form.html`. Test: `tests/test_quiet_browser.py`.

**Interfaces — Consumes:** `BrowserSession.show_tab(job_id)`.

- [ ] Failing tests: `test_show_tab_route_calls_session` (fake session records job id; POST `/review/7/show`
  → 303 to `/review/7`, recorded `[7]`); `test_show_tab_route_tab_closed` (show_tab raises RuntimeError → error
  page, status 409, no 500); `test_review_page_has_show_tab_button` (captcha state page contains
  `action="/review/{jid}/show"`, and no longer says "The tab is in front").
- [ ] Implement route and a small `show` form button macro used in ready, done, error and captcha states.
- [ ] Run tests; pass. Full suite. Commit.
