# Submit trusted applications by itself — design

## Why
C wants runs to be automatic, stopping only for info C must give. C chose "Submit, but only trusted jobs": the
app presses the final Submit by itself only when nothing on any page was new this time; anything new still
stops before Submit. Submitting can't be undone.

## What counts as trusted (all must hold for this job, this run)
1. Every page moved on without a Review stop (`auto_pages` covers every page). A page C reviewed means C gave
   or confirmed something: stop before Submit.
2. Nothing was worked out new by Claude for this job:
   - an unknown page handled by Claude's fresh pick (a replayed saved page rule is fine);
   - an odd label read by Claude for the first time;
   - a question matched to a saved one by Claude for the first time;
   - a choice match Claude made for the first time;
   - a field fix or site-error fix Claude worked out;
   - a page Claude read for missed questions (its layout hadn't been checked before).
3. No missed questions, no fill problems, no sections problems (already true when every page auto-continued).
4. The last page is the Submit-only page ("final"), not the "none" case (no Next and an oddly worded Submit).

## Submitting
- The app clicks the one visible button whose text is a submit word (Submit, Submit application, Send
  application, Finish/Complete application, Apply). More than one, or none: no click, stop as today.
- Then it waits up to 20 s for the page to change: a confirmation (thank you / received / submitted / applied
  text, or the form gone without errors) marks the job Applied with applied_at, and the slot's note says it was
  submitted. Site errors or no change: stop with "Pressed Submit, but the site didn't confirm it; check the tab."
  Never pressed twice.
- Profile setting "Submit trusted applications by myself", on by default (C's choice), so C can turn it off.

## Approaches
- Picked: a per-job "something new" flag set by the Run's own Claude hooks (each knows when it asked Claude rather
  than used a rule), checked at the final page.
- Rejected: comparing rule tables before and after a job: jobs run in parallel and several tables are global.
- Rejected: counting Claude calls globally: same parallel problem.

## Left to the builder
How hooks find their job (thread-local slot for lookups; the slot whose browser call is running for fill-time
hooks), confirmation wording list.
