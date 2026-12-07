# Every AI decision becomes a saved rule (part 1) — design

## Why
C wants the app to solve anything new once (C for personal info, Claude for everything else), then keep the
answer as a rule it applies by itself next time, with no Claude call. An audit of every Claude call found three
decisions that are re-asked every time, and no single place to see what has been learned.

## Audit (2026-12-06)
Saved as rules already: unknown pages (`page_patterns`, incl. steps C told Claude), what an odd field asks /
whether it is a question / answer type (`question_aliases`), questions the scan missed (`question_rules`), C's
answers (`questions`, auto after 3 confirms).

Re-asked every time:
1. `pick_choice` (answer -> one of the form's choices): an in-memory cache for one run only.
2. `match_question` (new wording -> a saved question): never saved.
3. `missed_questions` (Claude reads the page for missed questions): runs on every page of every application.
4. Operating odd widgets (date formats, search-then-pick, custom checkboxes): hand-coded, nothing learned. Part 2.

Per-job writing (scores, feedback, cover letters, drafted essays, tone) is per job on purpose: not rules.

## Goals
- 1-3 above are asked once and remembered across restarts; the remembered result is used even when Claude is off.
- One "What the app has learned" section on Profile lists every kind of rule with Forget.

Non-goals: widget learning (part 2, its own design); editing rules in place (Forget, then it is learned again).
Anti-goal: a remembered rule must never fill something wrong that Claude would have refused, so a rule only
applies when its inputs are exactly the same.

## Approaches
- **A. Small rule tables beside the existing ones (picked).** One table per decision, keyed by exactly what
  Claude was given, checked before Claude is asked. Matches how `page_patterns`/`question_aliases` work today.
- B. One generic "AI answer cache" keyed by a hash of each prompt. Less code, but the rules are unreadable on a
  Profile page and any prompt-text change silently drops everything learned.
- C. Turn each Claude answer into the existing answer memory (e.g. save "3.75 - 4.00" as the GPA answer). Breaks
  the next form with different ranges.

## Design
- `choice_matches(norm_answer, options_sig, strict, choice, question, uses, created_at)`, key
  (norm_answer, options_sig, strict). options_sig = hash of the form's choices, normalized and sorted. choice NULL =
  Claude said none fits (also remembered). A wrapper around the picker in `Run` checks it first and saves Claude's
  result; with Claude off or stopped, the saved result is still used.
- `question_matches(norm_text, question_id, kind, cands, created_at)`. `answers.lookup` checks it after the exact
  wording. A match is used while its saved question exists. "None of them" is remembered with the number of saved
  questions of that kind, and Claude is asked again only once there are more. Lookups made with Claude off don't
  record a "none".
- `checked_pages(host, sig, created_at)`, sig = hash of the found fields' labels and types. The missed-question
  check is skipped for a page already checked, unless C presses "Check this page again" or re-scans. A page is
  marked checked only when nothing was missed or every miss was learned as a site question (so an unlocatable
  miss is still flagged every time).
- Profile: one "What the app has learned" section: pages, site questions (both existing), field readings, question
  matches, choice matches, checked pages; Forget on each row.

Left to the builder: names of helpers, page wording.
