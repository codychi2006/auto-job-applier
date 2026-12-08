# Fast prefill on pages the app has seen — design

## Problem
C: "why does prefilling take so long? It should be almost instant after Save and fill, or when opening a page,
unless it is new."

## Where the time goes (systematic-debugging, phase 1)
Measured with the real browser on the test forms (`/tmp/bench`, not committed):

| step | time |
|---|---|
| open the page and wait for it to settle | ~3 s (1.5 s fixed wait + 2 × 0.7 s "stable" checks) |
| page map (`page_map`) | ~0.01 s |
| prefill, text boxes | ~0.15 s each (blur check) |
| prefill, custom dropdowns | ~2 s each (open, wait, click) |

The browser part is a few seconds. The rest is Claude, and on a page the app has seen before Claude still runs:

1. **The whole-page read (`read_page`, writing model, up to 16k tokens) runs on nearly every page.** The
   "known page" skip almost never fires, for three reasons:
   - The page signature hashes every line of text in the form's root, not just the questions. Where the page has
     no `<form>` (Workday) that is the whole page, job title and all, so the same page for another job is "new".
   - A page is only remembered after a read with no guesses, notes or rule changes. The first read of a page
     nearly always guesses something, so it is never remembered.
   - Every question has to have an answer, so one optional question C always skips makes Claude read the page
     again every time.
2. **Follow-up questions** ("If yes, explain") that appear after filling are always sent to Claude, even when
   saved answers cover them.
3. **Saved-answer matching:** a question with no saved answer is remembered as "no match" only until any new
   answer of its kind is saved. After that, every page asks Claude twice again for it (classify, then match
   against *all* saved questions).

## Fix
1. Page signature = host + each control's kind, label, options and required flag, in page order. A new question
   still changes it; the job title, help text and file names don't.
2. Remember a page after any finished read that wasn't cut short and refused nothing. Guesses and notes are
   shown on Review once; what C confirms there becomes a saved answer.
3. A known page is skipped when every required question and every writing question has an answer. Optional
   questions C left empty don't bring Claude back.
4. Follow-ups: the new controls go through the rules first (Profile, saved answers, saved choice matches, no
   Claude). Claude reads only when the rules leave a required or writing question empty and that page state
   wasn't read before. A follow-up read is remembered like a page read.
5. Stale "no match": reuse the remembered kind (no classify call) and only compare against questions saved
   since the last check.

"Check this page again" still forces a read. Claude off: unchanged.

## Not changed
Fixed browser waits (dropdowns, settling) stay: sites depend on them, and other threads (human-style filling)
own that code.
