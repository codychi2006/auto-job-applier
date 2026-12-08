# Fix the site's errors when Next doesn't move — design

## Why
C asked to fix the "Next didn't move" stop. Today, when the site refuses Next (it flagged something), the run
stops with a generic message and C has to find the problem in the tab. Most of these are format errors on values
the app typed (a phone the site wants as "(631) 555-0100", a date in another order), which Claude can fix once
and the app can remember, the same way as field fixes (PR 47).

## Approaches
- **Picked: read the errors next to each filled field, fix them with field fixes, retry Next once.** Reuses
  `fieldfix` (same safe list of fixes, same per-site rules). A fix is saved only after Next then moves, so a
  wrong guess is never remembered.
- Rejected: hand the whole page to Claude as an instruction ("fix the errors"): steps from `follow_instruction`
  can't change a value's format, and the result isn't tied to a field rule.
- Rejected: retry Next with no change: the site gives the same error.

## Design
1. When Next is stuck, the session reads, for every field the app filled on this page, the error text next to it
   (`fieldfix.field_info`'s error, or `aria-invalid="true"`), plus page-level alerts (`[role=alert]`).
2. For each flagged field with an answer: Claude (`ai.fix_field`, given the error text) picks a fix. New fix kind
   `digits`: type the answer's digits into a pattern of X's ("(XXX) XXX-XXXX", "+1 XXX-XXX-XXXX") for phone-like
   boxes. A saved fix for that field that the site still rejects is forgotten.
3. Fixes are applied, then Next is pressed once more. When the page moves on, each fix is saved as a field fix
   rule (used first next time, with no Claude call), and the run carries on.
4. Otherwise the run stops as before, but the message names what the site said: "The site flagged: Phone: Enter a
   valid phone number; ..." A flagged field the app had no answer for is info C must give, so it is listed too.
5. Claude off or out of credit: saved fixes still apply when filling; step 2 is skipped; the stop names the
   errors.

Anti-goals: never press anything but the same Next button again (never Submit); never send other fields' values.

Left to the builder: helper names; how `digits` treats extra digits (country code) — the pattern's X count wins,
taking the answer's last digits.
