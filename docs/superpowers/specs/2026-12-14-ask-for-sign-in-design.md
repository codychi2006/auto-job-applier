# Ask for sign-in when the app can't sign in, and export saved sign-ins

## Why
Runs stop at sign-in walls the app can't get past: Amazon and ByteDance (C has an account, the app has no password),
and sites where C already had an account but the app tried to create one. Today the job stops with "sign in yourself
in the tab", and there is no place to give the app that site's password for this time and next time. Worse, when the
app tries to create an account that already exists, it has already saved its generated password as if the account
were made, so from then on it retries that wrong password and never asks.

C also wants all saved sign-ins in one text file: per site, the website name, the username/email and the password,
each on its own line.

## Goals
- A job stopped at a sign-in shows a small form under its message (Review page, "needs you" list): site, email
  (prefilled), password, **Save and continue**. Saving stores the sign-in for that site (replacing any password the app
  made up there) and continues the job from its tab, where the app signs in with it.
- When creating an account, if the site says the email already has an account, the app forgets the password it just
  generated (the account was never made) and stops with the ask form instead.
- Profile: **Download my sign-ins (.txt)**. One block per site: `Company (host)` or `host`, email, password, blank line
  between blocks. The default "accounts you already have" password from Profile is the first block.
- The saved-accounts table on Profile lists both kinds: made by the app, entered by C.

## Non-goals
- Microsoft-style multi-step sign-in (a lone "Sign in" button, then an email page, then a password page, often
  with phone approval). Separate follow-up.
- Adding a sign-in for an arbitrary site from the Profile page.
- Encrypting the stored passwords (they already sit in the local SQLite database, as before).

## Anti-goals
- A second account on a site where the app already has (or was given) a sign-in.
- The export written to disk by the app, inside the repo, or logged. It is built in memory per request and sent as a
  download with `Cache-Control: no-store`. The server listens on localhost only (uvicorn default).
- Showing a password C typed back in any page other than the existing Profile table / the export.

## Approaches considered
1. **Inline form on the stopped job (chosen).** The job already stops with a message and a Continue button; the form
   sits next to it and reuses Continue. Small, and fits how C already handles stopped jobs.
2. Pause the run mid-job and wait for a password in a modal. The runner has no "waiting for C's input" state for
   sign-in; adding one is a larger change for the same outcome.
3. Ask for every site's password ahead of time on Profile. C doesn't know which host a site signs in on
   (e.g. `amazon.jobs` vs `account.amazon.com`), so this guesses wrong.

## Design
- **Where the host comes from:** the host of the page showing the sign-in form when the job stopped (as the app
  already uses for `site_accounts`). Stored on the job in a new `jobs.signin_host` column when the runner stops on a
  sign-in message (SIGN_IN, NO_PASSWORD, SIGN_IN_FAILED); cleared when the job continues.
- **site_accounts.made_by:** new column, `app` (default, existing rows) or `you`.
- **POST /jobs/{id}/sign-in** (email, password): requires the job's `signin_host`; saves
  `save_site_account(host, email, password, job_id, made_by="you")`; then the same as Continue.
- **Already-exists detection:** after the create-account click in `filler.sign_in`, if the page still asks to sign in
  and its text matches "already (exists|in use|registered|have an account|associated)", call `on_exists()`; the
  browser session's handler deletes the account row it just saved for that host. The job then stops with NO_PASSWORD
  (or SIGN_IN_FAILED when C's default password was tried), both of which show the form.
- **Message wording:** NO_PASSWORD and SIGN_IN_FAILED point at the form ("enter the site's sign-in below").
- **Export:** GET `/sign-ins.txt`, `PlainTextResponse` with `Content-Disposition: attachment; filename="sign-ins.txt"`
  and `Cache-Control: no-store`. Name line: the job's company and host when the account has a job, else the host.
  The default sign-in block is named `Default sign-in (sites without their own)`. Nothing saved: a short line saying so.
- Profile shows a one-line warning by the download link that the file holds every password in plain text.

## Left to the builder
Exact form layout and wording within the above; test fixtures for the "already exists" page.
