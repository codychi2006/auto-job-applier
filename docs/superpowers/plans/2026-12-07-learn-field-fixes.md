# Learn field fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A filled field that didn't stick is fixed by a saved rule or by Claude's pick from a fixed list of safe fixes, and a working fix is saved per site and field.

**Architecture:** New `app/fieldfix.py` holds the check, date patterns, the fixes, the rule table and the orchestration; `filler.fill` calls `fieldfix.set_checked` per field; `Run` installs Claude's `ai.fix_field` as the fixer, like the choice picker.

**Tech Stack:** Python, Playwright (sync), SQLite, pydantic models for Claude output, pytest.

**Spec:** `docs/superpowers/specs/2026-12-07-learn-field-fixes-design.md`

## Global Constraints
- Fixes act only on the field (and its own option list); never press any other button.
- Claude gets only this field's label, type, placeholder, trimmed HTML (values stripped, ≤2000 chars), nearby error text, intended answer and current value.
- One Claude try per field per fill; Claude off/stopped: rules still apply.

## Review Focus
- A rule that no longer works is forgotten and the field is worked out again (Task 4).
- Claude answers "none" or raises: field reported as a problem, nothing saved (Task 4).
- Checked types only: text-like, date types, checkbox; choice types untouched (Task 1).
- Phone masks: "(631) 555-0100" counts as stuck for "6315550100" (Task 1).
- A date answer in a plain text box ("05/2027") checked by date, not letters (Task 1).

---

### Task 1: Pure helpers
`fieldfix.stuck(field_type, intended, current) -> bool | None` (None = not checked for this type);
`fieldfix.format_date(value, pattern) -> str | None` (tokens MMMM, MMM, MM, M, DD, D, YYYY, YY; other chars kept).
Tests `tests/test_fieldfix.py`: tel digits; text letters+digits case-insensitive; date "2027-05-15" vs "05/15/2027" stuck; month only; checkbox "Yes"/""; select → None; format_date("May 2027","MM/YYYY")=="05/2027", ("2027-05-15","DD.MM.YY")=="15.05.27", ("2027-05-15","MMM D, YYYY")=="May 15, 2027", non-date → None.

### Task 2: Rule table
Table `field_fixes(host, label_norm, field_type, fix TEXT, uses INTEGER DEFAULT 0, created_at, PRIMARY KEY(host,label_norm,field_type))`.
`fieldfix.saved_fix(host,label,ftype) -> dict|None`, `save_fix(host,label,ftype,fix: dict)`, `used_fix(...)`, `forget_fix(host,label_norm,ftype)`, `field_fixes() -> list[dict]`. Tests: save/read/forget; label normalized via `answers.normalize`.

### Task 3: Claude pick
`ai_models.FieldFix(fix: Literal["format","type_keys","type_enter","type_pick_first","click_label","none"], pattern: str = "", text: str = "", note: str = "")`; `ai.fix_field(info: dict, client=None) -> FieldFix` with score model. Test with `FakeClient`: sent text holds label, placeholder, intended, current, html; never another field.

### Task 4: Run a fix and orchestrate
`fieldfix.field_info(page, f) -> dict` (placeholder, html trimmed and value attrs stripped, error text);
`fieldfix.apply_fix(page, f, value, fix: dict) -> None`;
`fieldfix.set_checked(page, f, value, setter, fixer=None) -> str | None` (None = stuck, else problem text): rule → (fails: forget) default setter → check → fixer → check → save.
`fieldfix.set_fixer(fn)` module hook.
Browser tests with fixture `tests/fixtures/forms/odd_fields.html`: a "Start date" box that clears any value not matching MM/YYYY on change; a phone box; a plain text box. Fake fixer returns format MM/YYYY → stuck and rule saved; second fill uses the rule with fixer that raises; rule broken (fixture variant) → forgotten; fixer "none" → problem text, nothing saved.

### Task 5: Wire in
`filler.fill` uses `fieldfix.set_checked` for every field (ChoiceNotFound handling kept); non-choice failures become problems. `Run.__init__` installs `fieldfix.set_fixer(ai.fix_field wrapper)` when `interpret` is given; `_stop_ai` sets None. Profile "What the app has learned" lists field fixes with Forget (`/learned/forget-fix`). Tests: runner installs and clears; web lists and forgets. Full suite.
