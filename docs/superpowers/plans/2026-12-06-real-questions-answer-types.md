# Real questions only, with the right answer type: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use `- [ ]`.

**Goal:** No phantom questions on Review; each question gets the right input. **Spec:** `docs/superpowers/specs/2026-12-06-real-questions-answer-types-design.md`

## Review Focus
- A real field that happens to be aria-hidden but visible (rare): skipped; acceptable, C sees it in the tab.
- Claude says not-a-question for a required field: still listed in the "Skipped" line with its wording.
- Old alias rows (no verdict/type columns): treated as question, type "".
- Claude off: stored verdicts apply, nothing else changes.

### Task 1: Scanner skips hidden helpers
`filler.py` SCAN_JS loop: `continue` for `aria-hidden="true"` inputs and `tabindex=-1` inputs with opacity 0 on self or up to 3 ancestors.
Fixture `tests/fixtures/forms/react_select_required.html` (Greenhouse-style react-select + required input + a real text field).
Test `test_scan_skips_react_select_required_input`: fields == the combobox + the text field only.

### Task 2: Verdict and type from Claude, remembered
`ai_models.FieldMeaning` += `is_question: bool = True`, `answer_type: Literal[yes_no, choice, search, date, number, text, writing] = "text"`.
`ai.interpret_field(...) -> FieldMeaning` (question blank -> label/context). DB `question_aliases` += `is_question INTEGER DEFAULT 1`, `answer_type TEXT` (MIGRATIONS).
`answers.read_field(label, field_type, options=(), context="", interpreter=None) -> Reading(question: str, is_question: bool, answer_type: str)`; interpreter returns FieldMeaning-like (attrs). `plain_question` = `read_field(...).question`.
Tests in `tests/test_ai_choice.py`, `tests/test_answers.py`: verdict + type stored and reused without Claude; legacy row -> (plain, True, "").

### Task 3: Run and Review
`PlanQuestion` += `skip: bool = False`, `answer_type: str = ""`. `Run._ask` sets ask/skip/answer_type from `read_field`. Skipped questions: no lookup, no prefill, no record, not counted/rendered; Review shows "Skipped, not questions: …".
Template by `answer_type` (only when the field has no options of its own for yes_no; choice needs options): yes_no -> two radios Yes/No; search -> text input + note; date/number -> typed input.
Tests in `tests/test_runner_ai_fallback.py`: skipped question not on Review and not recorded; yes_no renders radios; search renders the note.
