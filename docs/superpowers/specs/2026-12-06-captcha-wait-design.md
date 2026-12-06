# CAPTCHAs: hand them to C, then carry on by itself — design

## Why
C asked for something to address CAPTCHAs. The app won't solve or bypass them (solver services work against the
sites' anti-bot rules). Instead it makes them quick for C: show the tab, say so on Review, and resume on its own.

## Goals / anti-goals
- When the app would pause (no form on open, Next didn't move, unexpected page) and the tab shows a CAPTCHA, the
  slot goes to state `captcha`, the tab is brought to the front, Review says "Solve the CAPTCHA in the browser
  window; the app carries on by itself once it's gone."
- The worker checks the tab every 2 s; once no CAPTCHA is visible it resumes where it paused (re-run Next, or pick
  up from the tab like Continue). Other forms keep preparing meanwhile.
- After 15 minutes it gives up into the normal paused state with Continue.
- Never solves, clicks or types into a CAPTCHA. Invisible reCAPTCHA v3 badges don't count.

## Approaches
1. **Detect + wait + auto-resume (chosen with C).**
2. Paid solver service: rejected (anti-bot rules, cost, sends page to a third party).
3. Plain pause with Continue: works today but needs C to come back to the app.

## Design
- `filler.CAPTCHA_JS` / `has_captcha(page) -> bool`: a visible (≥ 60×60 px) iframe whose src matches
  recaptcha (not the invisible v3 badge), hcaptcha, challenges.cloudflare.com/turnstile, arkoselabs/funcaptcha,
  or a visible `.g-recaptcha`, `.h-captcha`, `.cf-turnstile`, `#px-captcha` element.
- `BrowserSession.captcha_shown(job_id) -> bool` and `show_tab(job_id)` (bring to front).
- `Run._pause(slot, msg, resume)` replaces the four pause `_fail`s; with a CAPTCHA it records
  `self._captchas[job_id] = (deadline, next_check, resume)` and sets state `captcha` (counts as in progress).
- Worker loop: a due captcha check becomes action `captcha`; `_check_captcha` re-schedules, times out to
  `_fail(slot, CAPTCHA_TIMEOUT)`, or resumes (`"next"` → `_next`; `"open"` → `_open` with `_continue`).
- Review page: state `captcha` shows the message (auto-refreshing as today).
