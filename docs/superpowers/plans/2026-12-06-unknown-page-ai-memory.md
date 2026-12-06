# Unknown Page AI + Memory Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On an `"unknown"` page, use a remembered verdict or Claude's verdict to click a safe button or sign in with a saved password; otherwise pause with Claude's note.

**Architecture:** Browser work lives in `filler` (snapshot, fingerprint, act). Claude call in `ai.classify_page`. Memory in `db.page_patterns`. `Run._next` orchestrates up to 3 assisted steps.

**Tech Stack:** Python, Playwright, pydantic structured outputs, SQLite, FastAPI/Jinja.

**Spec:** `docs/superpowers/specs/2026-12-06-unknown-page-ai-memory-design.md`

## Global Constraints
- Never click a control whose text matches the final/submit words (`submit|send application|finish application|complete application|^apply$|^apply now$`) or `submit|send|apply|finish|complete`.
- Never type a password not returned by `filler.known_passwords(host)`; `sign_in(..., on_create=None)`.
- At most `MAX_ASSISTS = 3` assisted steps per `_next`.
- Snapshot never contains input values.
- Pause copy: `UNEXPECTED_PAGE + " Claude thinks this is: " + note` when a note exists.

## Review Focus
- Claude names a button that isn't on the page → pause, nothing clicked. Test Task 4.
- Claude says click "Submit application" → refused. Test Task 4.
- Claude unavailable (AIStop) → plain part-1 pause, run continues without AI. Test Task 4.
- Remembered click that no longer moves the page → pattern deleted, pause. Test Task 4.
- Sign-in verdict with no saved password → pause. Test Task 4.

---

### Task 1: filler snapshot, fingerprint, act
**Files:** Modify `app/filler.py`; Create `tests/fixtures/forms/odd_next.html`; Test `tests/test_unknown_pages.py`
**Produces:**
- `page_snapshot(page) -> dict` keys `host, path, title, headings[list[str]], buttons[list[str]], inputs[list[[label,type]]], text`
- `page_fingerprint(snap: dict) -> str`
- `is_final_text(text: str) -> bool`
- `BrowserSession.snapshot_page(job_id) -> dict`, `BrowserSession.act_on_page(job_id, action: str, button: str | None) -> (outcome, fields)` with outcomes as `next_page`.
- `next_page`: changed-but-empty page with no Next/Submit returns `"unknown"` (was `"stuck"`).
- [ ] Tests: snapshot of email_gate page 2 has buttons `["Sign in"]`, inputs `[["Email","email"]]`, no values; fingerprint equal when digits/button order differ, differs across hosts; `is_final_text("Submit application")` True, `"Next →"` False; `act_on_page(1,"click","Go on")` on odd_next.html → `"next"` with next page's fields.
- [ ] Run, FAIL; implement; run, PASS; commit.

### Task 2: Claude verdict
**Files:** Modify `app/ai_models.py`, `app/ai.py`; Test `tests/test_unknown_pages.py`
**Produces:** `PageVerdict(kind: Literal["sign_in","email_step","continue","verification","confirmation","error","other"], action: Literal["click","sign_in","ask"], button: str | None, note: str)`; `ai.classify_page(snap: dict, client=None) -> PageVerdict` using `score_model()`.
- [ ] Test with FakeClient: returns the verdict, prompt contains the snapshot's button texts and title.
- [ ] Run, FAIL; implement; PASS; commit.

### Task 3: memory
**Files:** Modify `app/db.py`; Test `tests/test_unknown_pages.py`
**Produces:** table `page_patterns(host, fingerprint, kind, action, button, note, uses INTEGER DEFAULT 0, created_at, PRIMARY KEY(host, fingerprint))`; `save_page_pattern(host, fp, kind, action, button, note)`, `page_pattern(host, fp) -> dict|None`, `page_patterns() -> list[dict]`, `forget_page_pattern(host, fp)`, `use_page_pattern(host, fp)`.
- [ ] Test round trip, forget, uses increments.
- [ ] Run, FAIL; implement; PASS; commit.

### Task 4: runner assists
**Files:** Modify `app/runner.py`; Test `tests/test_unknown_pages.py`
**Consumes:** Tasks 1-3. Run's injected Claude call: `Run(..., classify=ai.classify_page)` default via module attr so tests monkeypatch `runner.classify_page`.
- [ ] Tests (FakeSession with `snapshot_page`/`act_on_page`/`next_page` scripted): remembered click → acts, no Claude call, ends `done`; AI click verdict → acts, pattern saved; AI Submit verdict → paused with note, nothing acted; button not on page → paused; ask → paused with "Claude thinks this is", pattern saved; AIStop → plain UNEXPECTED_PAGE; remembered click returning "stuck" → pattern forgotten, paused; sign_in with no saved password → paused; 3 assists all "unknown" → paused.
- [ ] Run, FAIL; implement; PASS; commit.

### Task 5: Profile page list + Forget
**Files:** Modify `app/main.py`, `app/templates/profile.html`; Test `tests/test_unknown_pages.py`
- [ ] Test: saved pattern shows host and note on `/profile`; POST `/page-patterns/forget` with host+fingerprint removes it.
- [ ] Run, FAIL; implement; PASS; full suite; commit.
