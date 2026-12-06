# Unexpected pages never count as finished (safety net) — design

## Why
Applications were marked done before anything happened. After each page the app looks for a Next button and
for a Submit button (`filler.next_page`). When it finds neither it returns `"none"`, and `Run._next` marks the
slot `done`. "Sign in", "Log in" and "Create" buttons are never treated as Next, so pages such as OCLC's sign-in
after account creation, or an email step whose button the app doesn't recognize, ended as "done".

## Goal
An application is only "done" when the app has seen evidence that only Submit is left. Any other dead end stops
on Review as "Needs you: unexpected page", with the existing Continue button.

Non-goals (part 2, separate design): asking Claude what the page is, acting on it, remembering it per site.
Anti-goal: never click Submit, never type a password the app doesn't already store.

## Approaches
1. **Treat every "none" as unexpected.** Simplest, but one-page forms whose submit button has unusual wording
   ("Apply for this job") would stop being finished, a regression.
2. **Split "none" (chosen).** `filler.next_page` returns `"none"` only when the page still holds an application
   form (`looks_like_application`: a resume upload or a name field), i.e. a one-page form with an oddly worded
   Submit. Everything else — no Next, no Submit, no application form, or a page mid-navigation — returns a new
   outcome `"unknown"`.
3. **Widen the button vocabulary.** Doesn't solve the class of bug: the next unseen page still finishes.

## Design
- `filler.next_page`: where it returns `"none"` (no next button), rescan the page; `"none"` only if
  `looks_like_application(fields)`, else `"unknown"`. A page that can't be read (navigating) is `"unknown"`.
- `Run._next`: `"unknown"` → `_fail(slot, UNEXPECTED_PAGE)`. The job shows on Review / For later with the message
  and the Continue button, which picks up from the tab as it is now.
- `UNEXPECTED_PAGE` text: "Needs you: the app reached a page it doesn't recognize (for example a sign-in or an
  email step), so it stopped instead of marking this done. Finish that step in the app's browser tab, then press
  Continue."
- `"none"` keeps finishing as today (one-page form), `"final"` unchanged, `"stuck"` unchanged.

## Tests
- Browser fixture: a page with only an email box and a "Sign in" button after Next → `"unknown"`.
- Greenhouse one-page form still `"final"`/`"none"`.
- Runner: `"unknown"` outcome → slot `error`, `prep_error == UNEXPECTED_PAGE`, never `done`.
