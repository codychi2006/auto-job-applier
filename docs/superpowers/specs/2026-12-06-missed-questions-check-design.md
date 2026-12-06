# Missed questions: Claude checks each page against what the app found — design

## Why
The Nooks application was marked finished although some of its questions were never answered: the page scan
didn't detect them, so they never reached Review, were never filled, and nothing noticed. PR 30/31 stop false
finishes on pages the app doesn't recognize; this is the other gap, a recognized form page whose scan is
incomplete. Scanner fixes help one site at a time; C asked whether AI can catch these in general.

## Goals
- On every application page the run prepares, Claude compares the page's visible text with the questions the
  app found and lists the questions it missed.
- Missed questions are shown on Review (answer them in the tab) and again on the finished card, and a page with
  missed questions never auto-continues.

Non-goals: Claude filling the missed questions itself (it only flags them); fixing every scanner gap.
Anti-goals: blocking the run when Claude is unavailable; flagging what the app handles on purpose (resume /
cover letter uploads, Education / Work Experience entries, questions already answered on the site).

## Approaches
1. **Check when each page is scanned (recommended).** One quick Claude call per page, in parallel with the
   answer lookups. Catches misses while C is still on Review, on every page of a multi-page form.
2. **Check only before marking finished.** Pauses the job as "Needs you" instead of done, but only sees the last
   page; earlier pages are already behind.
3. **No AI, page-structure count.** Free, but guesses about what a "question block" looks like are exactly what
   failed here.

## Design
- **Page text** (`filler.question_text(page)`, `BrowserSession.page_text(job_id)`): the visible text of the
  application form (the open dialog root, else the `<form>` holding the most fields, else the body), whitespace
  collapsed, capped at 8,000 characters. No input values are read.
- **Claude** (`ai.missed_questions(page_text, found) -> MissedQuestions`, schema in `ai_models.py`, via
  `ai._call` with the score model): `found` is the scanned fields' labels (plain question when one was made) and
  types. Returns `questions: [{question, required}]`: questions the candidate must answer on this page that
  aren't in the found list. Told to skip resume / cover letter uploads, Education / Work Experience entries,
  questions that already show an answer, and the same question under different wording.
- **Run**: `Run._plan` submits the check to the lookup pool beside the question lookups (it counts toward the
  same "all done → prefill" counter). The result goes on `Slot.missed` (this page) and is added to
  `Slot.missed_all` (the whole application). No Claude (`_no_ai`, no AI configured) or any error: no check, no
  flags. `AIStop` sets the run's no-Claude notice like other calls.
- **Review**: a red card above the questions: "The app couldn't find these questions on this page. Answer them
  in the tab:" with each question (required ones marked).
- **Auto-continue**: `_can_continue` is false when `slot.missed` is non-empty.
- **Finished card**: when `missed_all` is non-empty, the done note lists them: "Before you press Submit, answer
  these in the tab (the app couldn't fill them): …".
- **Learned per site (C's follow-up ask: "remember" means the app parses it itself next time, no AI):** for each
  miss, the app looks for the question on the page by its wording (`filler.locate_fields`: the element whose text
  is the question, then the nearest block holding controls). If found, `(host, question, required)` is saved in a
  new `question_rules` table. On every later page of that site, `BrowserSession` adds remembered questions the
  scan didn't find (`filler.with_remembered`); an unlabelled field found that way takes the question as its label.
  A block of 2+ short choice buttons (Yes / No) becomes a new `buttons` field type, filled by clicking the button
  with the answer's text. Review marks which misses were learned; the Profile page lists them with Forget.
- **Re-check hook:** `Run.check_missed(job_id)` runs the same check on demand; the "Check this page again" button
  (built in the odd-fields thread) calls it.
- **Root cause for Nooks**: fixed separately in the scanner once the debug save shows which widgets were missed.

## Left to the builder
Exact prompt wording; where the counter change sits in `_plan`; test doubles follow `runner.classify_page`'s
module-attribute pattern.
