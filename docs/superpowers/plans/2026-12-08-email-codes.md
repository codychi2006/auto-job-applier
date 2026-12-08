# Email verification codes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When a site asks for an emailed code or link, the app reads it from C's Gmail and carries on.

**Architecture:** A new `app/mailcodes.py` reads Gmail over IMAP (stdlib `imaplib`) and pulls out a code or a
verification link with rules (no Claude). `runner._assist` gains two verdict actions, `enter_code` and `open_link`;
the browser session gains `open_link`. Settings live in `db` settings and are edited on the Profile page.

**Tech Stack:** Python 3, `imaplib`, `email`, BeautifulSoup (already a dependency), FastAPI/Jinja, Playwright, pytest.

**Spec:** `docs/superpowers/specs/2026-12-08-email-codes-design.md`

## Global Constraints

- Settings keys: `gmail_address`, `gmail_app_password`. Feature off when either is blank.
- IMAP host `imap.gmail.com`, port 993, SSL; mailbox `"[Gmail]/All Mail"`; fetch with `BODY.PEEK[]` only (never
  STORE, EXPUNGE, or anything that changes mail).
- Wait up to 120 s, polling every 5 s; accept mail received at or after `since - 60` s.
- The app password, a code, or a link's query string never reaches `trace.log`, an error shown to C, or Claude.
- Pause text on timeout: "Couldn't find the code in your email within 2 minutes. Type it in the browser tab and press
  Continue." (`runner.NO_EMAIL_CODE`)
- Never type a code into a password box; never press a submit-like button (`filler.is_final_text`).

## Review Focus

1. Two emails from the same site (an old code and a new one): the newer one wins. Test in Task 1 (`fetch`).
2. A Workday email from `myworkday.com` for host `oclc.wd1.myworkdayjobs.com`: matched by company name. Task 1.
3. An email with an unsubscribe link and a verify link: only the verify link is picked. Task 1.
4. Gmail refuses the login: the error shown on Profile has no password in it. Task 1 + Task 3.
5. A remembered `enter_code` page on a later job fetches a fresh code, never reuses the old one. Task 2.

---

### Task 1: Gmail reader (`app/mailcodes.py`)

**Files:** Create `app/mailcodes.py`; Test `tests/test_mailcodes.py`

**Interfaces (Produces):**
- `CODE_KEY = "email_code"` (the fill value meaning "the emailed code")
- `@dataclass Found: code: str | None; link: str | None; sender: str` (sender = sender's domain)
- `configured() -> bool` (both settings non-blank)
- `extract_code(text: str) -> str | None`
- `extract_link(html: str, text: str, domains: set[str]) -> str | None`
- `site_matches(host: str, sender: str, text: str) -> bool`
- `fetch(host: str, since: float, want: str = "code", timeout_s=120, poll_s=5, imap=None, sleep=time.sleep, clock=time.time) -> Found | None`
  (`want` is `"code"` or `"link"`; `imap` is a factory returning an `imaplib.IMAP4_SSL`-like object, for tests)
- `test_connection(address: str | None = None, password: str | None = None, imap=None) -> str | None`
  (None when it worked, else Gmail's message with the password masked)
- `class MailError(Exception)` with masked message

- [ ] **Step 1: Failing tests** in `tests/test_mailcodes.py`:
  `test_code_next_to_word` ("Your verification code is 482913" -> "482913"), `test_code_alnum` ("one-time passcode:
  K7Q2XZ" -> "K7Q2XZ"), `test_code_ignores_years_and_phones` ("© 2026 ... call 631-555-0100", no code word -> None),
  `test_link_picks_verify_over_unsubscribe`, `test_link_ignores_other_domains`, `test_site_matches_workday_by_company`
  (host `oclc.wd1.myworkdayjobs.com`, sender `myworkday.com`, text mentions "OCLC" -> True; text about "Acme" -> False),
  `test_fetch_newest_matching_after_since` (fake IMAP with old + new code from same site -> new),
  `test_fetch_only_peeks` (fake records commands; none of STORE/EXPUNGE/COPY; fetch spec contains `BODY.PEEK[]`),
  `test_fetch_single_unmatched_verification_mail_is_used`, `test_fetch_times_out_none` (fake clock),
  `test_login_error_masks_password`.
- [ ] **Step 2:** `pytest tests/test_mailcodes.py -q` fails (module missing).
- [ ] **Step 3:** Implement. Search with `SINCE <date of since-60s>`, read `INTERNALDATE` and skip older than
  `since-60`; newest first. Code regex: a 4-8 char token with at least one digit, within ~40 chars after
  code/verification/one-time/passcode/OTP/PIN. Company token: first host label not in a generic set (www, jobs,
  careers, apply, boards, wd1-wd12, myworkdayjobs, greenhouse, lever, ashbyhq, smartrecruiters, icims, taleo).
- [ ] **Step 4:** Tests pass.
- [ ] **Step 5:** Commit `feat: read verification codes and links from Gmail`.

### Task 2: Use it in the run

**Files:** Modify `app/ai_models.py` (PageVerdict.action adds `"enter_code"`, `"open_link"`; new
`code_input: str | None = None`), `app/ai.py` (PAGE_INSTRUCTIONS: use enter_code / open_link instead of ask for
emailed codes and links), `app/runner.py` (`_assist`, sign-in-failed paths), `app/filler.py`
(`BrowserSession.open_link`); Test `tests/test_email_codes_run.py`.

**Interfaces:**
- Consumes Task 1's `mailcodes.fetch`, `configured`, `CODE_KEY`.
- Produces `BrowserSession.open_link(job_id: int, url: str) -> (outcome, fields)`: opens url in a new tab of the
  job's context, waits for load, closes it, reloads the job tab, returns `_read_now`.
- Remembered as page patterns: `enter_code` stored with fills `[[code_input, CODE_KEY]]`; `open_link` with no fills.
- `runner.NO_EMAIL_CODE` (text in Global Constraints). Slot state `"checking email"` while waiting (added to
  `IN_PROGRESS`).

- [ ] **Step 1: Failing tests** (fake session from `tests/test_unknown_pages.py` style, `mailcodes.fetch`
  monkeypatched): `test_enter_code_types_code_and_presses_button` (act_on_page gets
  `("click", "Verify", [("Code", "482913")])`, job finishes, pattern saved with CODE_KEY, never the code),
  `test_remembered_enter_code_fetches_fresh_code`, `test_enter_code_without_settings_pauses_as_today`
  (prep_error starts with UNEXPECTED_PAGE, fetch never called), `test_enter_code_timeout_pauses_with_message`
  (prep_error == NO_EMAIL_CODE), `test_enter_code_refuses_password_box`, `test_open_link_opens_and_rereads`,
  `test_sign_in_failed_tries_link_then_signs_in`, `test_code_not_in_trace`.
- [ ] **Step 2:** Tests fail.
- [ ] **Step 3:** Implement in `_assist`: before the safety check, for `enter_code` require `configured()`, the box
  in the page's inputs and not a password box, the button on the page and not final; fetch with `since` = when this
  slot first saw this page fingerprint (`slot.seen_at[fp]`), then `act_on_page("click", button, fills=[(box, code)])`.
  For `open_link`: fetch `want="link"`, then `session.open_link`. On `None`, return the pause note NO_EMAIL_CODE.
  In the two SIGN_IN_FAILED places: when `configured()` and the site has an account, fetch a link since the account
  was created (fallback: 10 minutes ago), open it, then `act_on_page("sign_in")`; only fail if that doesn't move.
- [ ] **Step 4:** New tests and `tests/test_unknown_pages.py tests/test_gate_pages.py tests/test_oclc_trace.py` pass.
- [ ] **Step 5:** Commit `feat: enter emailed codes and open emailed links during a run`.

### Task 3: Profile settings

**Files:** Modify `app/main.py` (profile GET/POST, new `POST /profile/test-email`),
`app/templates/profile.html`; Test `tests/test_email_codes_web.py`.

- [ ] **Step 1: Failing tests:** saving address + password stores both; blank password keeps the saved one; the
  Forget box clears it; the page never shows the saved password; Test connection shows "Connected" or the masked
  error (mailcodes.test_connection monkeypatched).
- [ ] **Step 2:** Tests fail.
- [ ] **Step 3:** Implement, following the site-login fields' pattern. Help text: "Turn on 2-Step Verification, then
  make an app password at myaccount.google.com/apppasswords. Saved only on this computer; the app only reads mail."
- [ ] **Step 4:** Tests pass; full suite passes.
- [ ] **Step 5:** Commit `feat: Gmail settings and Test connection on Profile`; update README with setup.
