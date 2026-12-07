# Learn how to fill odd fields — design

## Why
C wants runs to be automatic: anything new is solved once (Claude for format, input type, odd widgets) and kept
as a rule. Today the app fills each field with hand-written code. A dropdown or search box that can't find the
answer becomes a Review problem; every other field that doesn't take (a date typed in the wrong format, a masked
phone box, a custom checkbox) fails silently, and C finds out when the site refuses Next.

## Picked approach (C chose option 1 of 3)
Check every filled field; when it didn't stick, Claude picks a fix from a fixed list the app can run safely; a
fix that works is saved per site and field and used next time with no Claude call.
Rejected: Claude writing free-form browser steps (can't be checked as safe, e.g. could press Submit; brittle);
hand-coding more widgets per site (nothing learned, every new site needs code).

## Goals
- A field whose value didn't stick is noticed, fixed when a fix exists, and reported when none works.
- A working fix is a rule: (site, field wording, field type) -> fix. Applied first next time; a rule that stops
  working is forgotten and worked out again.
- Rules show in Profile > What the app has learned, with Forget.

Non-goals: fixing "Next didn't move" errors from the site's own messages (a later step); Education/Work entry
blocks (their own filler); file uploads.
Anti-goals: never press a button outside the field (no Submit, Next, Apply); never send other fields' values to
Claude.

## Design
**Check.** After the app sets a field, it reads it back (`read_current`). It counts as stuck when:
- text-like boxes (text, email, tel, url, number, textarea): same letters and digits as intended (a phone mask's
  punctuation is ignored; digits-only compare for tel);
- date, month, date_parts and text boxes whose answer is a date: same year and month (and day when given);
- checkbox: ticked state as intended;
- select, radio, listbox, combobox, buttons and checkbox groups keep their current handling (they already report
  a choice they can't find; custom dropdowns don't expose a readable value to check). (Builder's call.)

**Fixes** (the fixed list; each acts only on the field and its own option list):
- `format`: type the answer in a pattern built from MM, M, DD, D, YYYY, YY, MMM, MMMM and separators (e.g.
  "MM/YYYY"), typed key by key like a person (masked boxes drop pasted text).
- `type_keys`: type the answer key by key instead of pasting.
- `type_enter`: type the answer, then Enter.
- `type_pick_first`: type the answer (or `text`, a shorter search word Claude gives), then pick the first
  option shown.
- `click_label`: click the field's label or wrapper (styled checkboxes and radios).

**Claude.** Given the field's label, type, placeholder, its own HTML (trimmed to 2,000 characters, values
removed), any error text next to it, the intended answer and what the box holds now, Claude returns one fix (with
its pattern or search word) or "none". The app runs it and checks again. One Claude try per field per fill.

**Rules.** Table `field_fixes(host, label_norm, field_type, fix JSON, uses, created_at)`, key (host, label_norm,
field_type). With a rule, the app runs its fix instead of the default; if the check fails, the rule is forgotten
and the default plus Claude run as for a new field.

**Reporting.** A field still not stuck after its fix is a Review problem ("Couldn't fill X; fill it in the tab"),
so it stops the run as a dropdown problem does today.

**Claude off or out of credit.** Saved rules still apply; nothing new is asked; failures are reported.

## Left to the builder
Helper names; where the fixer hook lives (same pattern as `set_choice_picker`); exact error-text lookup.
