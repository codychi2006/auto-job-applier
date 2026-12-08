# Claude reads and fills each page like a person, rules first — design

## Why
C sees the app miss a lot of questions. Today Claude never fills a page. A hand-written scanner (`SCAN_JS`)
decides which fields exist, and every later step (Profile fill, saved answers, Claude's field readings) only sees
what it found. Claude's one look at the whole page is the missed-questions check (`ai.missed_questions`). That
check only flags misses, reads at most 8,000 characters of text, is skipped once a layout is in `checked_pages`
(so a new question on a familiar layout slips by), and never runs after prefill (follow-up questions such as
"If yes, explain" go unseen unless C presses "Check this page again"). A question the app can't locate by wording
becomes a red "answer this in the tab" note.

C wants Claude to read and fill the application the way a person would, except where a learned rule applies.
When Claude reasons it would do better than a rule, it adds a narrower rule for that situation or replaces the
rule.

## Decided by C
- **Approach A** (below): Claude reads a map of the whole page in one call; the app does the filling.
- **New questions** (no rule, no saved answer, not in Profile): Claude fills its best answer from the Profile,
  resume and saved answers, marks it on Review as Claude's guess, and the page waits for C (no auto-continue).
- **Rule overrides** (my proposal in the thread, not objected to): Claude may narrow or replace rules Claude made.
  It never overwrites C's own answers, C's Profile, or steps C taught or told; for those it only adds a note on
  Review.

## Goals
- Every question a person could see and answer on a form page gets filled or flagged: native inputs, ARIA
  widgets, choice buttons, and anything the scanner doesn't know.
- Rules still go first and cost nothing; Claude adds what they don't cover.
- Follow-up questions that appear after the app fills the page are read and filled too.
- Claude's disagreement with a Claude-made rule turns into a saved narrower rule (or a replaced rule) that the app
  applies by itself next time.
- With Claude off, out of usage or failing, the app behaves exactly as today.

## Non-goals
- Claude driving the browser click by click, or reading screenshots.
- Unknown non-form pages (sign-in, email steps): unchanged, `page_patterns` / `classify_page` keep handling them.
- The OCLC saved-steps replay fix (its own thread).
- Profile "Fix with Claude" per rule (its own thread). This design reuses that thread's per-kind rule rewrite helpers
  for "replace" (see Dependencies).

## Anti-goals
- Pressing Submit / Apply / Send / Finish / Complete, or any button that isn't one choice of a question.
- Typing into a password box, or sending what is typed in text boxes to Claude.
- A Claude guess about C going out without C seeing it.
- Claude silently changing anything C decided.
- Claude reading a page it already fully knows (cost) or being the reason a run stalls (any failure = today's flow).

## Approaches
- **A. Page map + one Claude read per page (picked by C).** The app outlines every usable control in reading
  order with stable ids; Claude returns what to put in each; the app fills with its existing widget code. One call
  per page plus one per follow-up round; works with the Claude Code backend (text only).
- B. Claude drives the browser in a tool loop (computer-use style). Most human, but dozens of calls per page,
  slow, needs tools the `claude -p` backend has turned off, and hardest to keep from Submit. Rejected (also
  rejected in the 2026-12-06 unknown-page designs).
- C. Keep the scanner; Claude's missed-question check also says how to fill each miss. Cheapest, but the scanner
  still defines what a question is, so the blind spots stay.

## Design

### 1. Page map (`filler.page_map(page) -> PageMap`)
New `MAP_JS` over the form root (open dialog, else the `<form>` holding the most controls, else `body`; same choice
as `QUESTION_TEXT_JS`). It walks the DOM in order and emits two kinds of lines:
- **Text**: headings, labels, legends, help text and other visible text blocks, cleaned, each capped at ~300 chars.
- **Controls**: every visible, enabled control a person can use: `input` (not hidden/submit/button/password),
  `select`, `textarea`, `[contenteditable=true]`, `[role=radio|checkbox|switch|combobox|listbox|textbox|spinbutton]`,
  `button[aria-haspopup=listbox]`, `[aria-pressed]` buttons, and radio/checkbox groups (one entry per group,
  options listed). The existing `helper()` rule skips invisible required-check inputs. Each control gets
  `data-aja-id="cN"` and reports: kind, its own label/aria text, options (native select options, group option
  texts; a closed custom dropdown reports "opens a list"), required marks (same tests as `SCAN_JS`), and a state:
  for choice controls the chosen option text, for text-like boxes only `filled` / `empty` (never the text).
- Output: `PageMap(lines, controls: dict[id -> MapControl], sig)`. `sig` = hash of host + text lines + control
  kinds/labels/options, without states, digits removed (same idea as `page_fingerprint`).
- The outline is capped at ~30,000 characters; when cut, the read covers the first part and the page is never
  treated as fully known (so it doesn't auto-continue).
- Each scanned `Field` (from `scan_form`) is linked to its map control by element identity, so Claude sees which
  controls the rule layer already handles.

### 2. Rule layer first (unchanged, plus exceptions)
The page goes through today's flow first: replay told steps, `scan_form` + remembered site questions, `plan_fill`
(Profile map), saved answers (`answers.lookup`, `question_matches`), choice fitting (`choice_matches`), field
readings (`question_aliases`), field fixes. Each decision is recorded with **where it came from**
(`RuleRef(kind, key, owner)`, owner `you` or `claude`):
- owner `you`: Profile values, C's saved answers (`questions`), steps C taught or told, `page_patterns` with
  source you/told, rule exceptions C accepted.
- owner `claude`: `question_aliases`, `question_matches`, `choice_matches`, `field_fixes`, `question_rules`,
  `page_patterns` source claude, the built-in Profile label map (`PROFILE_MAP`, app-made: Claude may add an
  exception to it but not change it).
New: **rule exceptions** (§5) are checked before the general rule they narrow.

### 3. Claude reads the page (`ai.read_page(...) -> PageRead`, replaces `missed_questions` in `_plan`)
Input:
- the page map outline, with each rule-filled control annotated: `[c12] Phone — rule: Profile phone`,
  `[c7] Are you authorized… — rule: your saved answer "Yes"`, `[c9] GPA range — rule (Claude-made match): "3.75 - 4.00"`;
- Profile **keys** for contact details (name, email, phone, address, links: values stay on the machine, as in the
  unknown-page designs) and Profile **values** for everything else (school, degree, major, graduation, GPA,
  location, work authorization…);
- C's saved short answers (question → answer), the resume summary (`ai.resume_summary`), and the job's title,
  company and requirements excerpt.
Output (`ai_models.PageRead`):
- `items`: one per question Claude sees:
  `question` (plain wording), `controls` (map ids), `do` (`type` | `choose` | `tick` | `press` | `skip`),
  `value` or `profile_key`, `source` (`rule` | `profile` | `saved` | `resume` | `guess` | `essay`),
  `required`, `note` (one line, for guesses).
- `disagree`: `rule` (the annotation it disagrees with, by control id), `better` (value / profile_key / skip),
  `scope` (`this_question_on_site` | `this_question_everywhere`), `reason`.
Model: `writing_model()` (it answers questions, not just classifies). My call; the builder may switch to the
score model if tests on real pages show it's enough.

### 4. Merging and filling (`Run._plan` / `Run._prefill`)
- Items with `source=rule` matching what the rule layer already planned: nothing changes.
- Items on controls no `Field` covers: a new `Field` is built from the map control (`selector = [data-aja-id=cN]`,
  `field_type` from kind: text / textarea / select / radio / checkbox / checkbox_group / combobox / listbox /
  buttons / date) and added to the plan as a `PlanQuestion`, so `_set`, `_choose`, `_tick_group` and field fixes
  fill it as usual. The question is also saved to `question_rules` for the site through `locate_fields` (as the
  missed-question check does today), so the scanner finds it next time without Claude.
- `profile` / `saved` / `resume` items: filled; trusted the same way today's Profile and saved answers are.
- `guess` items: filled, shown on Review with "Claude's guess: <note>", unconfirmed. `_can_continue` is false
  while any guess is unconfirmed. Confirming or editing it saves the answer through the normal answer memory
  (3-confirm streak), which is what makes it a rule.
- `essay` items: the app calls the existing `ai.draft_answer` for the question, fills the draft, marks it as a
  draft, and the page waits (saved essays keep being reused per the fewer-stops design).
- `skip`: left alone, listed in the existing "Skipped, not questions" line.
- Safety checks before anything runs (like `check_steps`): every control id exists in the current map; `press`
  only targets an option button of a question (never a button matching the final/submit words); no password
  boxes; `profile_key` must have a value; `choose` value must be one of the control's options when known. A
  refused item is shown on Review as a question for C (today's red "answer in the tab" card) instead of filled.
- **Follow-ups**: after prefill the app rebuilds the map. If controls appeared that weren't in the previous map,
  Claude reads again with the new controls marked "new"; at most 3 rounds per page. Then Review / auto-continue as
  usual.

### 5. When Claude disagrees with a rule
- Rule owned by **C** (Profile, saved answer, steps C taught): the rule's value stays filled. Review shows
  "Claude thinks: <better> — <reason>" beside the question, with a button to use Claude's answer (which then goes
  through the normal answer memory). Nothing saved automatically. The page waits.
- Rule owned by **Claude** or the app:
  - `scope=this_question_on_site` → a new **rule exception** `rule_exceptions(host, question_norm, rule_kind,
    rule_key, better, reason, uses, created_at)`. Checked in the rule layer before the general rule, only for that
    exact site and question wording. Claude's value is filled now.
  - `scope=this_question_everywhere` → the Claude-made rule is **replaced** in place with the same kind of rule
    (via the rewrite helpers from the "Fix with Claude" thread). For `PROFILE_MAP`, which can't be replaced,
    it becomes a site exception instead.
  - Either way the first time it's shown on Review as "Claude changed a rule: <reason>" and the page waits once.
    Next time the exception / replaced rule applies by itself.
- An exception that later fails (the field doesn't take its value, or C changes the answer on Review) is deleted,
  as `field_fixes` does today.
- Profile "What the app has learned" lists rule exceptions with what they override, the reason, and Forget.

### 6. When Claude is skipped
- Claude off / `AIStop` / any error: no read; the rule layer runs exactly as today (including no missed-question
  check, as today).
- `read_pages(host, sig, created_at)`: a page whose map `sig` was already read, whose read had no guesses, no
  disagreements and nothing refused, and whose items are now all covered by rules, is not read again. This
  replaces `checked_pages` for form pages. Because the sig includes every question's text on the page (not just
  the ones the scanner found), a new question on a familiar layout changes the sig and gets read. "Check this page
  again" forces a read.

### 7. Trace log
`page.read` (map size, items by source, disagreements, refused items) and `page.followup` (new controls, round)
in `data/trace.log`, never values.

## Dependencies and overlap
- **"Make every AI decision a saved rule"**: its leftover "missed question Claude saw but the app couldn't find"
  is solved here (Claude now fills it through the map), so that thread shouldn't build it separately. Told the
  coordinator.
- **"Let Claude fix wrong learned rules"**: owns per-kind rewrite helpers for rules. "Replace" here calls them.
  If this ships first, the builder adds minimal in-place updates for `choice_matches`, `question_matches` and
  `question_aliases` in `rules.py` and the other thread reuses them.
- `missed_questions`, `MISSED_INSTRUCTIONS` and the `checked_pages` check in `_plan` are retired for form pages;
  `locate_fields` / `question_rules` stay.

## Tests (fakes, as in tests/fakeai.py and runner tests)
- `page_map` on fixtures: native inputs, react-select, Workday listbox, Ashby buttons, a div-based ARIA radio group
  and a `contenteditable` box the scanner misses; password box absent; text values never in the outline.
- Rule-filled controls annotated; Claude's item on an unscanned control becomes a `PlanQuestion` and is filled.
- Guess → Review flag and no auto-continue; confirming saves to answer memory.
- Disagreement with a C-owned rule → note only, value unchanged, nothing saved.
- Disagreement with a Claude-owned rule → exception saved (site scope) / rule replaced (everywhere scope);
  next run uses it with no Claude call.
- Follow-up round: a control revealed after fill triggers a second read; stops after 3 rounds.
- Safety: press on "Submit application" refused; unknown control id refused; password refused.
- Claude off / AIStop: identical plan to today.
- `read_pages` skip, and re-read when a new question changes the sig.

## Calls made after the builder check (mine, for C to check)
1. **Order of calls.** Today's per-field Claude calls (field readings, question matching, choice fitting) stay:
   they only run for wordings never seen and each becomes a saved rule. `read_page` runs once they've finished,
   just before prefill, so it sees every rule's decision. Claude off = today's path exactly.
2. **Trust of Claude's items.** `profile` and `saved` items Claude placed on a control the scanner missed are
   trusted like today's Profile choice fits (fewer-stops design). `resume` items count as guesses (flagged, page
   waits), since no saved fact backs them.
3. **Who owns a disagreement.** Claude says whether it disagrees with the *match* (which saved answer / choice /
   Profile key applies to this question: Claude-made, so exception or replace) or with the *value* itself (C's:
   note only). A saved answer reached through `question_matches` is therefore C's value on a Claude-made match.
4. **Which rules Claude can disagree with:** the Profile label map, `question_matches`, `choice_matches`, and
   `question_aliases` (reading / "not a question" / answer type). `field_fixes` already correct themselves;
   `question_rules` and `page_patterns` aren't in play on a filled form page. `rule_exceptions.better` holds a
   value, profile_key, saved question id, choice, or a reading, by `rule_kind`.
5. **Boxes the site filled itself** (Workday's resume parse): left alone as today; Claude is told they're filled
   and never types over them. Checking site-filled text is out of scope.

## Left to the builder
Exact `MAP_JS` and outline format, prompt wording, the field-type mapping details, where `RuleRef` lives on
`PlanQuestion`, Review wording and layout, Profile rendering of exceptions.
