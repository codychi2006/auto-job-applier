# Tell Claude what to do (Review and unknown pages), saved as a site rule — design

## Why
C wants to step in when the app misses something on a page, for example "add my work experience" or "use the
Autofill with Resume option", or when it stops on a page it doesn't recognize. C types what to do, Claude carries
it out on the page, and what was done is saved as a rule the app replays by itself next time on that site, with
no Claude call. "Remember" means a stored rule the app applies, not AI memory.

## Goals
- A "Tell Claude what to do on this page" box on Review (form ready) and on a paused page (error state, tab open).
- Claude turns the instruction plus a summary of the page into a short list of steps:
  `click` a button/link, `type` into a box (literal text, or a Profile key), `tick` a checkbox, `choose` an option
  in a question the app found, `upload_resume` into a file box.
- The app checks every step, does them in the tab, then re-reads the page and carries on as usual (new sections
  get filled from the library, a new page gets prepared, an unknown page gets handled).
- The steps are saved per site + page layout in the existing `page_patterns` table (new `steps` column,
  `action = "steps"`, `source = "told"`, note = C's words). They show under "Pages the app has learned" on Profile
  with Forget.
- Replay: when a page whose layout matches a "steps" rule comes up (a form page before it's prepared, or an
  unknown page), the app runs the steps itself first, once per page visit.

Anti-goals: never press Submit/Apply/Send/Finish/Complete; never type into a password box; nothing typed into the
page is sent to Claude (only labels, button texts and C's instruction).

## Approaches
1. **Steps list saved in page_patterns (chosen).** Reuses the learned-pages storage, Profile listing and Forget;
   replay is deterministic.
2. Let Claude drive the browser freely each time: no rule to replay, costly, hard to keep from Submit. Rejected.
3. A separate rules table: duplicates page_patterns. Rejected (coordinator: reuse existing storage).

## Design
- `ai_models.PageStep(do, target, value=None, profile_key=None)`, `PageSteps(steps, note)`;
  `ai.follow_instruction(snap, instruction, questions, profile_keys)`.
- `runner.check_steps(steps, snap, fields, profile)`: click target in snapshot buttons and not final; type target
  an input label that isn't a password box (value or a Profile key with a value); tick a checkbox input;
  choose target a found question label with the value among its options (when it has options); upload_resume needs
  a resume. A literal typed value equal to a Profile value is stored as that key. Any refused step → nothing runs,
  C sees why.
- `BrowserSession.do_steps(job_id, steps, resume_path)`: runs the steps (a click waits for what it brings but
  never presses Next itself), then reads the tab like `read_tab` → `(outcome, fields)`.
- `Run.tell(job_id, text)`: ready or paused slot; snapshot, Claude, check, run; save rule keyed by the page's
  fingerprint (for a ready form, the one taken when the page was first prepared); then `_after`.
- `Run._replay(slot)`: before planning a page (and first on an unknown page), look up a "steps" rule for the
  current snapshot; run it once per page; a rule whose steps fail is forgotten.
- Review form and paused card get the box; result line ("Claude did: …, saved for this site") on Review.

## Left to the builder
Exact wording, Profile-page rendering of steps.
