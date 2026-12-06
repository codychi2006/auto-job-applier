# Plan: checkbox groups and date fields

1. Fixture `tests/fixtures/forms/workday_questions.html`: a Workday-like CheckboxGroup in a virtual list (only ~4 rows
   drawn, scroll to draw more), a split date with Month/Day/Year spinbuttons that ignore programmatic fill
   (value only changes from key presses), a Month/Year date, a native `type=date`, and a lone consent checkbox.
2. Tests (fail first): scan finds one `checkbox_group` with its legend and drawn options, and one `date_parts` per
   split date (no "Month"/"Year" fields); `enrich_options` loads all group options; `plan_fill` asks them; `fill`
   ticks picks (scrolling) and types dates; already-ticked group goes to `already`; `fit_lookup` maps multi answers;
   `parse_date`; native date format; READ_JS reads both types; review form joins multiple ticked values.
3. Implement in `filler.py` (SCAN_JS, Field.parts, enrich, _set, READ_JS, read/clear), `answers.rule_kind`,
   `_questions.html`, `main.review_save`, `sections._fill_block` typing.
4. Full test suite; PR.
