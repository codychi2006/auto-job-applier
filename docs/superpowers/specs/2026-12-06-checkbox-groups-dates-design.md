# Checkbox groups and date fields (design)

## Why
On Workday (e.g. "Application Questions 1 of 2"), multi-select checkbox groups and split Month/Day/Year date
boxes don't get filled. C wants both asked once, remembered, and filled like any other question.

## Goals
- A group of checkboxes under one question (a `fieldset`/`[role=group]` whose inputs are all checkboxes, 2+ of them,
  with a legend or label; Workday's `fieldset[data-automation-id$="-CheckboxGroup"]`) is one question,
  field_type `checkbox_group`, with every option, including rows a virtual list hasn't drawn yet (scroll to load).
- Review page shows the options as tick boxes; picks are saved as one answer joined by "; " and reused next time
  (mapped onto this form's options; options that don't exist here are dropped).
- Filling ticks each picked option that isn't ticked; never unticks. A group with anything ticked already is
  "already answered" and skipped.
- Workday split date boxes (`dateSectionMonth/Day/Year-input`) outside Education/Work become one question,
  field_type `date_parts`, labelled by the form field's label. Answers like "May 2027", "05/2027", "2027-05-15"
  are parsed and typed into each box (click, type digits), falling back to fill. Profile grad date fills
  "graduation" dates.
- Education/Work section dates use the same typing helper.
- Native `type=date` / `type=month` inputs get YYYY-MM-DD / YYYY-MM from any of those answer spellings.

## Non-goals
- Unticking boxes, date pickers that are calendars only (no typeable box).

## Approaches
1. **One question per group (chosen).** Matches how the form asks it; one saved answer.
2. Keep per-checkbox questions but label them "Question: Option". Many questions per group, and virtual-list rows
   still go missing. Rejected.
3. Ask via AI to pick options. Out of scope; the saved answer covers repeats.

## Left to the builder
Exact JS for finding the scroll box; separators; how the onsite toolbar reads these types (READ_JS).
