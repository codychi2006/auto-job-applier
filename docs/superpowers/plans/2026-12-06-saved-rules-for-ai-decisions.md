# Saved rules for AI decisions (part 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Choice matches, question matches and missed-question checks are asked of Claude once and remembered; one Profile section lists and forgets every learned rule.

**Architecture:** Three new SQLite tables beside `page_patterns`/`question_aliases`, each keyed by exactly what Claude was given. A new `app/rules.py` holds the choice-match and checked-page helpers; `answers.lookup` owns question matches.

**Tech Stack:** Python 3, sqlite3, FastAPI + Jinja templates, pytest.

**Spec:** `docs/superpowers/specs/2026-12-06-saved-rules-for-ai-decisions-design.md`

## Global Constraints
- A rule applies only when its inputs are exactly the same (normalized answer + same choice set; normalized wording; same field list on the same site).
- Saved rules are used even with Claude off or stopped; nothing is *recorded* from a Claude-off lookup.
- An AIStop/exception from Claude is never saved as a rule.

## Review Focus
- Picker raises AIStop: nothing saved, AIStop still propagates (test in Task 1).
- Saved question match whose question was deleted: Claude asked again (Task 2).
- "None matched" remembered, then C saves a new question of that kind: Claude asked again (Task 2).
- A missed question that can't be located on the page: page not marked checked, still flagged next time (Task 3).
- "Check this page again" after a page was marked checked: Claude asked anyway (Task 3).

---

### Task 1: Remembered choice matches

**Files:** Create `app/rules.py`; modify `app/db.py` (SCHEMA), `app/runner.py` (`Run.__init__`, `_pick`, `_stop_ai`); test `tests/test_rules.py`.

**Interfaces — Produces:**
- `rules.options_sig(options) -> str` (sha1[:16] of sorted normalized options)
- `rules.saved_pick(question, answer, options, strict=False) -> str | None` (saved choice if still in options; None otherwise)
- `rules.remembering(picker) -> callable(question, answer, options, strict=False)`: saved row (incl. a saved "none") wins; else call picker, save result (choice or NULL), return it. Exceptions propagate, nothing saved.
- `rules.choice_matches() -> list[dict]`, `rules.forget_choice_match(norm_answer, options_sig, strict)`
- Table `choice_matches(norm_answer, options_sig, strict INTEGER, choice, question, uses INTEGER DEFAULT 0, created_at, PRIMARY KEY(norm_answer, options_sig, strict))`

- [ ] Tests: `test_pick_asked_once` (fake picker counts calls; 2 calls with same answer/options, options reordered → 1 call, same choice); `test_none_remembered`; `test_strict_is_separate`; `test_stop_not_saved` (picker raises AIStop → raises, table empty); `test_saved_pick_without_claude`; `test_forget_choice_match`.
- [ ] Run, see fail; implement; run, pass.
- [ ] In `Run.__init__` wrap `picker` with `rules.remembering` when not None; `_pick` with Claude off returns `rules.saved_pick(...)`; `_stop_ai` sets `filler.set_choice_picker(rules.saved_pick)`.
- [ ] Full suite passes; commit.

### Task 2: Remembered question matches

**Files:** modify `app/db.py` (SCHEMA), `app/answers.py` (`lookup`, new helpers), `app/runner.py:no_ai_lookup`, `app/main.py:_lookup`; test `tests/test_answers.py`.

**Interfaces — Produces:**
- `answers.lookup(text, field_type, matcher=..., classifier=..., learn=True)`
- `answers.question_matches() -> list[dict]` (with the saved question's text), `answers.forget_question_match(norm_text)`
- Table `question_matches(norm_text PRIMARY KEY, question_id INTEGER, kind TEXT, cands INTEGER, created_at)`

Order in `lookup`: exact wording → `question_matches` row: question_id set and question exists → that question; question_id NULL and `cands` == current count of saved questions of `kind` → `Lookup(None, kind, None, False)` with no classifier/matcher call → else classifier + matcher as today; when `learn`, save a found match, or a "none" with the candidate count (only when there were candidates or none — always). No-AI callers pass `learn=False`.

- [ ] Tests: `test_match_saved` (matcher counts; second lookup of the new wording calls neither matcher nor classifier and returns the answer); `test_match_used_without_claude` (after a saved match, `look(..., match=no_ai_match)` finds it); `test_deleted_question_reasks`; `test_none_reasked_after_new_question`; `test_no_learn_saves_nothing`.
- [ ] Fail → implement → pass; full suite; commit.

### Task 3: Remembered missed-question checks

**Files:** modify `app/db.py`, `app/rules.py`, `app/runner.py` (`_check_missed`, `check_missed`, `_plan`); test `tests/test_rules.py`, `tests/test_runner.py` as fits.

**Interfaces — Produces:**
- `rules.page_sig(host, found) -> str` (found: [(label, ftype)], normalized, sorted)
- `rules.page_checked(host, sig) -> bool`, `rules.mark_checked(host, sig)`, `rules.checked_pages() -> list[dict]` (host, count), `rules.forget_checked(host)`
- Table `checked_pages(host, sig, created_at, PRIMARY KEY(host, sig))`
- `Run._check_missed(slot, fields, force=False)`; host from `session.snapshot_page(job_id)["host"]` (any error → "").

Skip Claude when not force and checked. After a check: mark checked when every missed question was learned; also mark the sig of found + learned labels.

- [ ] Tests: second plan of the same page doesn't call `missed_questions`; force does; unlocatable miss → called again next time.
- [ ] Fail → implement → pass; full suite; commit.

### Task 4: One "What the app has learned" section

**Files:** modify `app/main.py` (profile route + forget routes `/learned/forget-choice`, `/learned/forget-match`, `/learned/forget-reading`, `/learned/forget-checked`), `app/answers.py` (`readings() -> list[dict]`, `forget_reading(norm_raw)`), `app/templates/profile.html`; test `tests/test_web.py`.

- [ ] Test: profile page shows a saved reading, match and choice under "What the app has learned"; each forget route removes its row and redirects.
- [ ] Fail → implement → pass; full suite; commit.
