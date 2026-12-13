# Responsible-use limits Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** A fit-score floor for Queue best jobs and a daily application cap, set on Profile.
**Architecture:** `app/limits.py` reads settings and counts today's applications; `main.queue_best` and
`runner.Run._submit` consult it.
**Tech Stack:** FastAPI, Jinja, SQLite, pytest.
**Spec:** `docs/superpowers/specs/2026-12-13-responsible-use-limits-design.md`

## Global Constraints
- Settings keys `fit_floor` (default 60, 0–100) and `daily_cap` (default 25, 0 = none, 0–500).
- "Today" is the local date of `applied_at` (stored as UTC ISO).

## Review Focus
- `applied_at` from yesterday late UTC but today local (or the reverse): counted by local date.
- Cap 0 never blocks.
- A bad `applied_at` string doesn't crash the count.
- Queue best with a typed min above the floor keeps the typed value.
- Profile saves with no limits fields (other forms) leave the settings untouched.

---

### Task 1: `app/limits.py`
**Files:** Create `app/limits.py`; Test `tests/test_limits.py`
**Produces:** `fit_floor() -> int`, `daily_cap() -> int`, `applied_today() -> int`, `cap_reached() -> bool`.
- [ ] Tests: defaults 60/25; applied today counted, yesterday not, local-date boundary, bad timestamp ignored;
  `cap_reached` true at cap, false with cap 0.
- [ ] Run, see fail; implement; run, see pass; commit.

### Task 2: Runner holds Submit at the cap
**Files:** Modify `app/runner.py`; Test `tests/test_submit_trusted.py`
- [ ] Test `test_daily_cap_holds_submit`: cap 1, one job already applied today → trusted job not submitted,
  note contains `runner.CAP_REACHED`.
- [ ] Implement: `_submit` returns False when `limits.cap_reached()`; the final-page note adds `CAP_REACHED`.
- [ ] Run, commit.

### Task 3: Queue best jobs, Profile and Jobs page
**Files:** Modify `app/main.py`, `app/templates/profile.html`, `app/templates/jobs.html`; Test `tests/test_limits.py`
- [ ] Tests: queue_best with min 10 stores 60; best_min() never under floor; queue_best at cap → 409 with
  "limit"; Profile saves `fit_floor`/`daily_cap` and rejects bad values; Jobs page shows "applications today".
- [ ] Implement; feeder `next_job` returns None at the cap; run, commit.

### Task 4: README
- [ ] "Responsible use" section; commit.
