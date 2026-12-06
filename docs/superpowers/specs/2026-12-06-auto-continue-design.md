# Save and Continue on its own (design)

## Why
C wants the app to move through a multi-page application without stopping on Review for pages it can already
answer, and to stop only when something needs C.

## What C decided
- A page moves on alone only with **trusted** answers: profile values and saved answers confirmed 3 times
  (`Lookup.auto`). Answers still in their confirmation streak and writing answers always stop for review.
- Optional questions without a trusted answer are left blank; unconfirmed guesses typed into them are cleared
  before moving on, so only trusted answers are sent.
- Always on, no setting.

## Behavior
After a page is prefilled, the run moves on by itself (same path as pressing "Save and fill" with nothing typed)
when all hold:
1. every required question has a trusted answer (`not no_memory and lookup.auto and lookup.answer`),
2. prefill reported no problems (e.g. a dropdown it couldn't set),
3. the plan isn't manual.
Otherwise the page waits on Review as today. Site errors ("stuck") and the Submit-only page already stop the run;
Submit is never clicked.

The Review page header lists the pages saved automatically ("Pages 1, 2 were filled and saved automatically").

## Approaches
- **Decide in the runner right after prefill, reuse `save_review` (chosen):** one place, reuses the Save path
  that clears unconfirmed guesses and records answers; stays out of `filler.py`, which another thread is changing.
- Decide in the browser layer: the review state and answer memory live in the runner, so it would duplicate them.
- One "Save all" button on Review: still needs C on every page, which is what C asked to drop.
