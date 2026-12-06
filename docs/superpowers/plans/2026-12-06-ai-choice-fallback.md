# AI fallback for odd fields and unmatched choices: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Claude rewrites odd fields as plain questions (remembered per wording), maps answers onto a form's own choices when text matching fails, and Workday search boxes always get Enter.

**Architecture:** Two new cheap Claude calls in `app/ai.py`. Aliases live in a new `question_aliases` table behind `answers.plain_question`. `filler` gets a module-level picker hook used by `_choose` and `sections.fill_skills`; the runner interprets and fits during its parallel lookup step.

**Tech Stack:** Python, Playwright (sync), SQLite, anthropic SDK structured outputs, pytest.

**Spec:** `docs/superpowers/specs/2026-12-06-ai-choice-fallback-design.md`

## Global Constraints
- Claude only on misses: new wordings and text-match failures. Model: `score_model()`, `max_tokens=2000`.
- A pick must be one of the given choices verbatim, else treated as none.
- Every AI failure (AIError, network, AIStop) falls back to today's behaviour, never raises out of fill/plan.

## Review Focus
- Picker returns text not in the list (case/space differences): normalise, else None. Test in Task 1.
- Claude off / AIStop mid-run: aliases still used, no picker calls. Test in Task 5.
- Search box whose results never change after Enter: stop after ~3s, then normal not-found path. Test in Task 3.
- Skills picker must not add a different skill: instruction forbids related-but-different; test with fake returning None in Task 4.
- Fitted answer accepted on Review must not overwrite the saved answer. Test in Task 5.

---

### Task 1: AI calls
**Files:** Modify `app/ai_models.py`, `app/ai.py`; Test `tests/test_ai_choice.py`
**Produces:** `ai.pick_choice(question: str, answer: str, options: list[str], client=None, strict: bool=False) -> str | None`;
`ai.interpret_field(label: str, field_type: str, options: list[str], context: str, client=None) -> tuple[str, str]` (plain question, kind "short"|"writing").
Models: `ChoicePick(choice: str | None)`, `FieldMeaning(question: str, kind: Literal["short","writing"])`.
- [ ] Tests: `test_pick_choice_returns_listed_option` (fake returns "3.75 - 4.00" -> same), `test_pick_choice_rejects_unlisted` (fake returns "4.0" -> None), `test_pick_choice_matches_case_insensitively` (" yes, i UNDERSTAND " -> "Yes, I understand"), `test_pick_choice_empty_options_no_call`, `test_interpret_field_returns_question_and_kind`, `test_interpret_field_blank_falls_back_to_label`.
- [ ] Run: fail. Implement. Run: pass. Commit.

### Task 2: Remembered wordings
**Files:** Modify `app/db.py` (table `question_aliases(norm_raw TEXT PRIMARY KEY, plain TEXT NOT NULL, kind TEXT, updated_at TEXT)`), `app/answers.py`; Test `tests/test_answers.py`
**Produces:** `answers.plain_question(label: str, field_type: str, options=(), context: str = "", interpreter=None) -> str`.
Key = `normalize(label if label else context)`. Order: alias hit -> plain; exact saved question for label -> label; interpreter None -> label (or context[:200] when label blank); else call interpreter, store alias, return plain. Interpreter exceptions -> label, nothing stored.
- [ ] Tests: `test_plain_question_uses_alias_without_ai`, `test_plain_question_skips_ai_for_saved_question`, `test_plain_question_stores_alias`, `test_plain_question_ai_error_returns_label`, `test_plain_question_no_ai_returns_label`.
- [ ] Fail, implement, pass, commit.

### Task 3: Filler: picker hook, Enter on search boxes, context, fitting
**Files:** Modify `app/filler.py`; Test `tests/test_choice_fallback.py` (+ HTML fixtures under `tests/fixtures/forms/`)
**Produces:** `filler.set_choice_picker(fn | None)` where `fn(question, answer, options) -> str | None`; `filler.ai_pick(question, answer, options, strict=False) -> str | None` (cached, swallows errors, None when no hook);
`Field.context: str = ""` (scanner fills the nearest preceding text, max 300 chars, only when the field has no own label);
`PlanQuestion.ask: str = ""`, `PlanQuestion.fitted_from: str | None = None`, property `PlanQuestion.text -> ask or field.label`;
`fit_lookup(q, picker=None)`: text fit first, else `picker(q.text, answer, options)`; sets `fitted_from` to the saved answer when the fitted choice differs; AI-picked answers keep `auto` only if the saved answer was auto.
`plan_fill`: unlabelled field with context becomes a normal question (no_memory False).
`_choose`: on `_find_option` miss with options showing, `ai_pick(f.label, step, texts)` then click it; Workday search box (`data-automation-id=searchBox` or inside multiSelectContainer) -> fill, press Enter, poll up to 3s until options differ from before; other comboboxes poll up to 3s for options before the Enter fallback.
- [ ] Tests (browser fixtures): `test_search_box_presses_enter_even_with_stale_list`, `test_search_box_gives_up_when_results_never_change`, `test_choose_uses_ai_pick_on_miss`, `test_choose_no_hook_raises_choice_not_found`, `test_scan_unlabelled_field_reads_context`; pure: `test_fit_lookup_uses_picker`, `test_fit_lookup_records_fitted_from`, `test_plan_fill_unlabelled_with_context_is_asked`.
- [ ] Fail, implement, pass, commit.

### Task 4: Skills use the picker
**Files:** Modify `app/sections.py` (`fill_skills`); Test `tests/test_sections.py`
On no match among results: `ai_pick("Skill", sk, texts, strict=True)`; None -> skills_missing as today.
- [ ] Tests: `test_skill_ai_pick_adds_chip`, `test_skill_ai_none_reports_missing`. Fail, implement, pass, commit.

### Task 5: Runner + Review wiring
**Files:** Modify `app/runner.py`, `app/templates/_questions.html`, `app/main.py` (or `filler.session()`) to install the hook; Test `tests/test_runner.py`
`Run.__init__(..., interpret=None, picker=None)`. In `_plan.run_one`: `q.ask = plain_question(...)` (when it differs from label), lookup on `q.text`, `fit_lookup(q, picker)`; when still no answer and the field has options, try profile candidates through picker (auto False). With `_no_ai` both are skipped (aliases still used). All lookups/records use `q.text`. `_save`: value equal to fitted answer with `fitted_from` set -> record `confirmed` with `fitted_from`. Template shows `q.text`, site label small when it differs.
- [ ] Tests: `test_plan_uses_plain_question_for_lookup`, `test_plan_fits_saved_answer_with_picker`, `test_plan_profile_value_through_picker`, `test_save_fitted_answer_counts_as_confirm`, `test_no_ai_skips_interpret_and_picker`.
- [ ] Fail, implement, pass, commit. Full suite, then PR.
