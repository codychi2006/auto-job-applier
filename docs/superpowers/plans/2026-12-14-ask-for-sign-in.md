# Ask for Sign-in and Export Sign-ins Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A job stopped at a sign-in asks C for the site's sign-in and continues with it; an account that already exists is not "made" twice; Profile downloads all saved sign-ins as text.

**Architecture:** Store the sign-in host on the job when the runner stops on a sign-in message; a small form on Review's "needs you" list posts the sign-in, which is saved to `site_accounts` (made_by `you`) and the job continues from its tab. `filler.sign_in` gains an `on_exists` callback fired when the site says the email already has an account. Export is an in-memory `PlainTextResponse`.

**Tech Stack:** Python, FastAPI, Jinja2, SQLite, Playwright, pytest.

**Spec:** `docs/superpowers/specs/2026-12-14-ask-for-sign-in-design.md`

## Global Constraints
- The export is never written to disk by the app; response has `Cache-Control: no-store` and `Content-Disposition: attachment; filename="sign-ins.txt"`.
- Never create an account on a host with a saved sign-in (existing rule, unchanged).
- Passwords are never logged (trace) or echoed back into the Review page.

## Review Focus
- Job stopped on sign-in but the session gave no host: fall back to the host of the job's apply_url (else url). Test in Task 2.
- Empty password submitted on the form: refuse with 400, save nothing. Test in Task 2.
- Export with nothing saved: a plain line, not an empty file. Test in Task 3.
- Form posted for a job not stopped on sign-in (no `signin_host`) and no URL: 409. Covered by the fallback test path.
- A password containing newlines/spaces: saved as typed (only surrounding newlines stripped from email). Not tested; low risk.

---

### Task 1: Data — `jobs.signin_host`, `site_accounts.made_by`, `delete_site_account`

**Files:** Modify `app/db.py`; Test `tests/test_ask_sign_in.py`

**Interfaces — Produces:**
- `db.save_site_account(host, email, password, job_id=None, made_by="app")`
- `db.delete_site_account(host: str) -> None`
- `jobs.signin_host TEXT` (via `update_job(signin_host=...)`)

- [ ] Test `test_site_account_made_by_defaults_to_app_and_records_you`: save without made_by → `site_account(h)["made_by"] == "app"`; with `made_by="you"` → `"you"`; `delete_site_account(h)` → `site_account(h) is None`.
- [ ] Run, see it fail; add the two MIGRATIONS entries + schema columns + function; run, pass; commit.

### Task 2: Runner stores the host; Review shows the form; POST saves and continues

**Files:** Modify `app/runner.py`, `app/main.py`, `app/templates/review.html`; Test `tests/test_ask_sign_in.py`

**Interfaces — Consumes:** Task 1. **Produces:** `runner.SIGN_IN_MSGS: tuple[str, ...]`; route `POST /jobs/{job_id}/sign-in` (form: `email`, `password`).

- [ ] Test `test_sign_in_stop_records_the_sign_in_host`: `SignInSession` (from `tests/test_apply_click.py`) whose `snapshot_page` returns `{"host": "acme.wd5.myworkdayjobs.com"}` → after the run, job's `prep_error == runner.SIGN_IN` and `signin_host == "acme.wd5.myworkdayjobs.com"`.
- [ ] Test `test_sign_in_host_falls_back_to_job_url`: session without snapshot → `signin_host` equals the host of the seeded job's url.
- [ ] Test `test_review_shows_sign_in_form_for_sign_in_stop`: job with `prep_error=runner.NO_PASSWORD, signin_host="h.example"` → `/review` HTML contains `action="/jobs/{id}/sign-in"` and `h.example`; a job with `prep_error=runner.NO_FORM` has no such form.
- [ ] Test `test_sign_in_form_saves_and_continues`: POST email/password → `site_account("h.example")` has them with `made_by == "you"`, `job_id == id`; the `_start_or_join` stub got the job with `_continue` True; `prep_error` cleared.
- [ ] Test `test_sign_in_form_needs_a_password`: empty password → 400, nothing saved.
- [ ] Implement: in `Run._fail`, when `msg in SIGN_IN_MSGS` (SIGN_IN, NO_PASSWORD, SIGN_IN_FAILED) `db.update_job(job_id, signin_host=self._page_host(job_id) or filler.site_host(apply_url or url))`. Reword NO_PASSWORD / SIGN_IN_FAILED / SIGN_IN to point at "the sign-in box below". Route reuses `continue_job`'s logic. Template adds the form when `j.signin_host and j.prep_error in sign_in_msgs`.
- [ ] Run, pass; commit.

### Task 3: "Already has an account" on create

**Files:** Modify `app/filler.py`; add fixture `tests/fixtures/forms/workday_account.html` behaviour `#exists`; Test `tests/test_apply_click.py`

**Interfaces — Produces:** `filler.sign_in(page, email, passwords, on_create, wait_ms=10000, on_exists=None)`; `filler.ACCOUNT_EXISTS_TEXT: re.Pattern`; `filler.forget_account(host)`.

- [ ] Test `test_existing_account_forgets_made_up_password`: fixture variant where create shows "An account with this email already exists" and stays on sign-in; with `_account(monkeypatch, [])` and `forget_account` recorded → fields still need sign-in, and forget was called for the host after `remember_account`.
- [ ] Implement: after the create click and `reach_form`, if still `needs_sign_in` and page body text matches `ACCOUNT_EXISTS_TEXT` (`already (exists|in use|registered|taken|associated)|already have an account|account (already )?exists`), call `on_exists()`. `_advance` passes `on_exists=lambda: forget_account(host)` when it passed `on_create`; runner `_assist` create path likewise.
- [ ] Run, pass; commit.

### Task 4: Export

**Files:** Modify `app/main.py`, `app/db.py` (join company), `app/templates/profile.html`; Test `tests/test_ask_sign_in.py`

**Interfaces — Produces:** `main.sign_ins_text() -> str`; route `GET /sign-ins.txt`.

- [ ] Test `test_export_lists_each_sign_in_block`: default login `c@x.com`/`Def1!`, an account on `acme.wd5.myworkdayjobs.com` linked to a job of company "Acme", one on `amazon.jobs` with no job → text equals
  `"Default sign-in (sites without their own)\nc@x.com\nDef1!\n\nAcme (acme.wd5.myworkdayjobs.com)\n...\n\namazon.jobs\n...\n"`; headers include `no-store` and the attachment filename.
- [ ] Test `test_export_with_nothing_saved`: body is `"No saved sign-ins.\n"`.
- [ ] Test `test_profile_links_export_and_warns`: Profile HTML has `/sign-ins.txt` and "plain text".
- [ ] Implement; Profile table title "Saved sign-ins" with a "By" column (app / you).
- [ ] Run, pass; commit.

### Task 5: Verify
- [ ] Full suite passes; README mentions the sign-in box and export.
