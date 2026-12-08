# Email verification codes and links: design

## Why

Sites like Workday and OCLC send a one-time code or a "verify your email" link while the app signs in, creates an
account, or applies. Today the app spots these pages (Claude labels them `verification` or `email_step`) and pauses
with "If it asked you to verify your email, do that, then press Continue." C wants the app to read the code or link
from their email and carry on by itself, so those jobs don't stall waiting for them.

## Goals

- When a page asks for an emailed code, the app finds the code in C's Gmail and types it in, then presses the page's
  (non-submit) button.
- When a site sends a verification link (often right after the app creates an account, or when sign-in says "verify
  your email first"), the app opens the link in the same browser, then picks the application back up (signing in
  again if needed).
- Setup is one Gmail address and one app password on the Profile page, with a "Test connection" button.

## Non-goals

- Other providers (Outlook, school Google accounts) and Google OAuth. The IMAP code works with any IMAP server, but
  only Gmail is set up and tested.
- SMS codes, authenticator apps, CAPTCHAs.
- Sending, deleting, archiving or marking mail read.

## Anti-goals (a failure even if it works)

- The app password or any code ends up in `data/trace.log`, an error message, or a Claude prompt.
- The app uses an old code or a link from another site's email.
- The app clicks an emailed link that isn't a verification link (unsubscribe, "not you?", job ads).

## Approaches considered

1. **IMAP with a Gmail app password (picked by C).** Python's built-in `imaplib`, no new dependencies, about two
   minutes of setup. The password can read the whole mailbox, but it stays in the app's local database and C can
   revoke it at myaccount.google.com/apppasswords.
2. **Gmail API with Google OAuth.** Read-only scope, but needs a Google Cloud project and credentials file, and
   personal projects in testing mode expire the sign-in every 7 days. Dropped.

## Design

**Settings (Profile page, new "Email codes" section).** `gmail_address` and `gmail_app_password` saved with
`db.set_setting`, like `site_login_password`: the password box never shows the saved value, "leave blank to keep",
and a "Forget" box. A "Test connection" button logs in and reports "Connected" or Gmail's refusal (with the password
masked out of the message). Help text links to the app-password page and says 2-Step Verification must be on. The
feature is off while either setting is blank, and the app behaves as today.

**New module `app/mailcodes.py`.**
- `fetch(host, since, timeout_s=120, poll_s=5)`: logs in to `imap.gmail.com:993` over SSL, opens `[Gmail]/All Mail`
  (so mail filtered out of the inbox or into Promotions is found; Spam is not searched), and polls for messages
  received at or after `since` minus 60 seconds (clock slack). Reads with `BODY.PEEK[]` so nothing is marked read.
  Returns the newest match as `Found(code=..., link=...)` or `None` on timeout.
- A message matches the site when its sender domain, links, or text mention the site's host or the company name
  (e.g. `oclc.wd1.myworkdayjobs.com` matches mail from `myworkday.com` that names OCLC). When nothing matches the
  site but exactly one verification email arrived in the window, it is used (sites often send from a generic
  address).
- `extract_code(text)`: a 4 to 8 character code (digits, or letters and digits) next to words like code,
  verification, one-time, passcode, OTP. Plain-text body first, else the HTML body's text. Years, phone numbers, and
  numbers in addresses are ignored.
- `extract_link(html, text)`: the link whose text or address says verify, confirm, activate or validate, on the
  site's domain or the email's sender domain. Unsubscribe, privacy, "not you" and tracking-only links are never
  picked.
- No Claude call. If the rules can't find a single code or link, the app pauses as today and says it couldn't find
  one in the email.

**Where it's used (`app/runner.py` `_assist`).**
- New verdict action `enter_code` (added to `PageVerdict.action` and the classify prompt): Claude names the code box
  (`code_input`) and the button. The app fetches the code, types it into that box (never a password box), presses
  the button (never a submit-like one), and goes on like a `click`. Remembered per site and page layout like other
  verdicts.
- New verdict action `open_link` for "we sent you an email, click the link" pages, and for the case where signing in
  after creating an account fails (`SIGN_IN_FAILED`): the app fetches the link, opens it in a new tab of the job's
  browser context, waits for it to load, closes that tab, then re-reads the job's tab (reloading it), signing in again
  with the saved password when it shows a sign-in form.
- `since` is when the page was first seen (or when the account was created), so an older code is never used.
- While waiting, the job's status shows "Checking your email for the code" (up to 2 minutes).
- On timeout or no match: pause with a new message, "Couldn't find the code in your email within 2 minutes. Type it
  in the browser tab and press Continue."

**Logging.** `trace.log` records that a fetch happened, whether a code or link was found, and the sender domain,
never the code, the link's query string, or the password. Errors from `imaplib` are re-raised with the password
removed.

## Testing

- Unit tests for `extract_code` and `extract_link` on real-shaped Workday, Greenhouse, OCLC and generic emails.
- `fetch` tested against a fake IMAP object (no network): time window, site matching, PEEK only, timeout.
- Runner tests with the fake session: `enter_code` types the code and moves on; no settings means today's pause;
  timeout pauses with the new message; `open_link` opens the link and re-reads the tab.
- A test that the password and code never appear in the trace log.

## Left to the builder

Exact regexes, polling interval, and how the Profile section is laid out, following the existing page's style.
