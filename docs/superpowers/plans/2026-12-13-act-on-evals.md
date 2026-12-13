# Act on the eval results Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Fix what the fit and form evals found, and make the before/after measurable without overfitting.

**Architecture:** Two page-map bugs are fixed at their root in `MAP_JS`; the form-reading prompt gets one general
rule for choice controls; fit bands become calibrated cutoffs fitted by cross-validation on C's labels and saved
next to the eval runs, with a held-out section in the fit report for jobs rated after calibration.

**Tech Stack:** Python 3.11+, Playwright, pytest.

**Spec:** the eval runs of 2026-12-13 (fit: Sonnet 5.5, prompt d05191e15e9c, 50 jobs, Spearman 0.74, agreement 56%;
forms: Opus 5.5, 54/58) and the coordinator's list in the project chat.

## Root causes (systematic-debugging, phase 1, reproduced on evals/forms/pages)

1. **Number-only dropdowns have no choices.** `blank` in `MAP_JS` strips every non-letter before testing for
   "Select...", so "2028" becomes "" and is dropped as a placeholder. Graduation year reached Claude as
   `select "Expected graduation year" empty`, and Claude fell back to `profile:grad_date`.
2. **A lone checkbox inside its own `<label>` gets the previous question.** `ownLabel` skips a wrapping label for
   checkboxes, and the `near()` fallback (text before the control) runs before the checkbox branch's `optText`.
   On mixed.html the certify box was labelled "Are you currently enrolled...", and the newsletter box was labelled
   "I certify...", which invites ticking the newsletter.
3. **Profile keys on choice controls.** The prompt says "for contact details use profile_key" and "value must be
   one of the choices", but never says a choice control needs a choice. Claude answered Degree with
   profile:degree ("Bachelor of Science", not a choice), the month and year with profile:grad_date, and "GPA 3.0
   or higher?" with profile:gpa ("3.7").
4. **Fit cutoffs.** Scores rank well (Spearman 0.74) but sit low: mean for jobs C calls strong is 66.4, under the
   prompt's 80 line, so 11 of 14 strong jobs land in maybe or poor.

## Global Constraints

- No AI in grading or calibration. Calibration only reads a saved fit run.
- Do not overfit: report cross-validated agreement, and report jobs rated after calibration separately.
- Bump `pagemap.READ_VERSION` (what Claude is told about a page changes).

## Review Focus

- A dropdown mixing numbers and a placeholder ("Year", "2026"...) keeps the placeholder out and the years in.
- A placeholder made only of dashes ("--") is still a placeholder.
- A checkbox labelled by `for=` keeps that label.
- Calibration with too few rows or a missing label refuses with a plain message instead of inventing cutoffs.
- Old runs without `cutoffs` still compare.

---

### Task 1: Page map fixes
**Files:** Modify `app/pagemap.py`; Test: `tests/test_pagemap_eval_bugs.py` (uses evals/forms/pages and a fixture).
- Tests: `test_number_only_dropdown_keeps_its_choices` (year select choices == ["2026","2027","2028","2029"]),
  `test_dash_placeholder_still_blank`, `test_lone_checkbox_takes_its_own_label` (certify and newsletter labels).
- Fix: `blank` never matches text holding a digit; checkbox/switch labels use `optText` before `near()`.
- Bump `READ_VERSION` to 4.

### Task 2: Choice controls need a choice
**Files:** Modify `app/ai.py` (`READ_INSTRUCTIONS`); Test: `tests/test_read_page_ai.py`.
- Test the instructions name the rule: profile_key only for text boxes; a choice control's value is one of its
  choices, a date split over month and year boxes, a yes/no about a Profile detail answered Yes/No.

### Task 3: Calibrated fit cutoffs
**Files:** Modify `app/evals/metrics.py`, `app/evals/fit.py`, `app/evals/record.py`, `app/evals/__main__.py`;
Create `app/evals/calibrate.py`; Tests: `tests/test_evals_calibrate.py`, `tests/test_evals_metrics.py`.
- `metrics.band(score, cuts=(80, 50))`, `metrics.fit_metrics(rows, cuts=(80, 50))` (adds `cutoffs` key).
- `calibrate.fit_cutoffs(rows) -> (strong, maybe)`: grid over 1..100, max agreement, ties by fewest far misses,
  then the middle of the tied range. `calibrate.cross_validate(rows, k=5) -> float` (folds by job_id order).
  `calibrate.calibrate(run) -> dict` with strong, maybe, job_ids, before (80/50), in-sample and CV agreement;
  refuses under 15 scored rows or a label with no rows.
- `record.save_calibration / load_calibration` (data_dir/evals/calibration.json).
- `fit.run_fit` uses saved cutoffs; adds `held_out` metrics for jobs not in the calibration set.
- CLI `python -m app.evals calibrate` prints before vs cross-validated agreement and saves.

### Task 4: Verify and document
- Run the touched tests, then the eval/pagemap suites; update README eval section with the before/after steps.
