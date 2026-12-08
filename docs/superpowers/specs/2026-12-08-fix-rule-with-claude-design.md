# Fix a learned rule with Claude — design

## Why
C saw a learned rule misfire (the Skills box looked like one) and asked whether Claude can fix a rule, or whether
the only way is by hand. Today the Profile page's "What the app has learned" list only has Forget: the rule is
dropped and worked out again from scratch, which can land on the same wrong answer.

## What (approved by C, 2026-12-08)
Every learned rule with a Forget button also gets a "Fix with Claude" box. C writes what's wrong; Claude rewrites
that one rule, as the same kind of rule, and it replaces the old one. The row then shows "(fixed by you)".

| Section | What Claude may change | Checked before saving |
|---|---|---|
| Pages | the steps on that page (click / type / tick / choose / upload resume) | no Submit-like click, no password box, Profile details that exist |
| Questions its scan missed | the wording; required or not | non-empty wording |
| Odd field labels | the plain question, or "not a question"; answer type | answer type from the fixed list |
| Questions that ask the same thing | which saved question it matches, or none | one of the listed saved questions |
| Answers matched to choices | the choice, or "none fits" | in the saved list of choices when known |
| Odd fields | another fix from the safe list | the safe list (FieldFix) |
| Pages already checked | — Forget only, nothing to fix | — |

A fixed rule is checked the next time it comes up, as rules are today: page steps that fail are forgotten, a
field fix that doesn't work is forgotten, a choice not in the form's list isn't used.

## Approaches
1. **Fix with Claude per rule on Profile (chosen)** — works for every kind of rule, from one place, without the
   page being open.
2. Tell Claude on the review page replaces rules for the fields mentioned — only reaches the page that's open now,
   so a rule that misfired on a page already left can't be fixed.
3. Forget only (today) — the rule can come back the same.

## How
- `app/rulefix.py`: one entry `fix_rule(kind, key, note, fixer)` per kind: load the rule, describe it to Claude
  with C's note, get a typed answer (pydantic model per kind), check it, save it in place with `fixed` = C's note.
- `ai.fix_rule(kind, rule_text, note, model)`: one structured call; instructions forbid inventing choices or
  steps the note doesn't ask for; `none`-style answers allowed.
- New column `fixed TEXT DEFAULT ''` on page_patterns, question_rules, question_aliases, question_matches,
  choice_matches, field_fixes. A later `INSERT OR REPLACE` by the app (Claude re-learning) resets it.
- New column `options TEXT DEFAULT '[]'` on choice_matches, saved for new matches so a fix can be checked
  against the list.
- Route `POST /learned/fix` (kind + key fields + note); errors shown on the Profile page like other errors.
- Claude unavailable: the box says so; nothing changes.

## Non-goals
- No manual edit form (C chose Claude).
- No live re-check in a browser tab when fixing.
