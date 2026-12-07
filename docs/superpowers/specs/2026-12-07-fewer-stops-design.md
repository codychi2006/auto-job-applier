# Fewer stops: only stop when C's info is needed (part 1) — design

## Why
C wants runs to be automatic, stopping only when the app needs information from C. An audit (2026-12-06) found
stops that need no info. This part removes three of them; the 3-confirm rule and the final Submit wait on C's
decision cards and are not changed here.

## Decided by C
- Essays: "Reuse my past essays only": a written question C answered before reuses the saved essay without a
  stop; a new written question still waits for C.

## Changes
1. **Repeat essays.** A saved writing answer is trusted (auto) like a trusted short answer. Guard (my call): an
   essay that names the company of the job it was written for is not reused for a different company, so "Why
   Acme?" text never goes to Beta. Such a question stops as before.
2. **Education / Work Experience pages.** They no longer always stop. The page stops only when an entry couldn't
   be filled (the report's problems, already part of the slot's problems). Extras C can tick on Review stay
   available on pages that do stop.
3. **Choices from the Profile.** A choice Claude matched from a Profile value (e.g. School "Stony Brook
   University" -> "SUNY Stony Brook") is trusted like a Profile value typed into a text box, since the match is
   now a saved rule. Matches of saved answers keep the saved answer's trust (decided by the 3-confirm card).

## Approaches
- Picked: change the trust (Lookup.auto) and _can_continue checks in place; everything else (records, Review
  page) already handles auto answers.
- Rejected: a separate "auto-continue policy" setting per stop kind. More UI, and C asked for automatic.
