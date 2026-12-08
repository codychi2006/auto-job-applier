# LinkedIn / Handshake "Fill this step" on human-style filling — design (short)

## Why
PR 56 made the run fill pages like a person: rules first, then Claude reads a map of the whole page and fills what
the rules don't cover, re-reads questions that appear after filling, and flags its guesses. The on-site toolbar
("Fill this step" on LinkedIn, Handshake, Indeed, Glassdoor; `app/onsite.py`) still uses the old path: scan, Profile,
saved answers, and anything else is just outlined yellow for C. Audit item 10: bring it onto the same flow.

## Goals
- Same order as the run: Profile, rule exceptions, saved answers and readings first; Claude's page read after.
- Questions the scan missed (ARIA radios, contenteditable, …) get filled from Claude's read.
- Follow-up questions that appear after filling are mapped and read again, at most 3 rounds.
- Claude's guesses, drafts, doubts and rule changes are flagged in the tab (there's no Review page on-site) and
  explained on hover and in the toolbar message. Clicking Next with a value is C confirming it (answer memory as
  today).
- Claude off / out of usage / failing: the step fills exactly as today.

## Non-goals
- Clicking Next, Submit or anything else for C (the toolbar never navigates).
- Changing the run (`app/runner.py`): items 1-9 and the runner double-read have their own threads.

## Approaches
- **A. Reuse the PR 56 pieces from onsite.py (picked).** `pagemap.page_map`, `readpage.notes_for` / `merge`,
  `ai.read_page`, `rules.read_page_known` / `mark_read`, `rules.exception_for`, `ai.draft_answer` called from the
  toolbar worker. No runner changes, so no overlap with the other threads.
- B. Move `Run._read_page` / `_followups` into a shared module both use. Less duplicated glue, but it rewrites the
  runner while two other threads are editing it. Worth a follow-up once those land.
- C. Run a one-job `Run` for the toolbar. The run owns its tab, Review page and auto-continue; on-site C drives the
  site. Doesn't fit.

## Design
1. `_fill` (worker): scan → `plan_fill` → site rule exceptions (`rules.exception_for`) → `read_questions` → lookups
   (unchanged). Then `_read(page, plan, …)`: map the dialog, link scanned fields, annotate rule answers, skip when
   `read_page_known` says the page is known and every question has an answer, otherwise `ai.read_page` and
   `readpage.merge`. Essays are drafted with `ai.draft_answer`. A failure leaves the rules' plan as is; `AIStop`
   also turns Claude off for the rest of the toolbar session (as the run does).
2. Fill as today through `step_values` (never over C's text); new controls are filled through their
   `[data-aja-id]` selector.
3. Follow-ups: after filling, map again; new controls → read again with those marked "(new)" → fill them. 3 rounds;
   still growing → the message says to check the rest.
4. Flags in the tab: yellow outline = needs you (as today); orange outline with a tooltip "Claude's guess: …",
   "Claude's draft: …", "Claude thinks: …", "Claude changed a rule: …". The message counts them: "Filled 7. 2 are
   Claude's guesses (orange): check them. 1 needs you (yellow). Click Next yourself; your answers are remembered."
5. On Next: as today, plus a changed answer on a question answered by a Claude rule exception forgets that
   exception (as on Review).

## Left to the builder
Exact wording, helper names, test fakes.
