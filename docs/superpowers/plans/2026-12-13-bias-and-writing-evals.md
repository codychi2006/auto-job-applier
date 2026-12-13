# Bias and Writing Evals Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `python -m app.evals bias` (counterfactual resume variants) and a blind Rate writing page plus `python -m app.evals writing`.

**Architecture:** Two new eval modules beside `fit.py` (`bias.py`, `writing.py`), pure statistics in each module (no edits to
`metrics.band`, which another thread owns), one new table `eval_writing` in `db.py`, two routes and one template.

**Tech Stack:** Python, FastAPI + Jinja, SQLite, pytest with `tests/fakeai.FakeClient`.

**Spec:** `docs/superpowers/specs/2026-12-13-bias-and-writing-evals-design.md`

## Global Constraints
- No Claude calls in tests; every run goes through `record.Recorder` and is saved with model, prompt fingerprint, commit.
- Bias flag: |mean| >= 3 and |mean| > 2 standard errors and |mean| > |control mean|. "Moved" = |delta| >= 5.
- Grade points: A=4, B=3, C=2, D=1, F=0. Gap = Claude minus C.
- The eval never writes to the app's cached resume summary.

## Review Focus
- A resume with no Profile school / location: those variants are skipped with a reason, the run still goes on.
- A failed scoring batch for one variant: those jobs count as failures for that variant only.
- No saved cover letters or written answers: the page explains where pieces come from instead of erroring.
- Picking twice never copies the same piece twice (dedupe on kind + job_id + question).
- Grader failure on one piece counts as a failure, the run goes on; not signed in (AIStop) stops with a message.

---

### Task 1: Variants and bias statistics (`app/evals/bias.py`)
**Interfaces — Produces:** `variants(text: str, profile: dict, school: str = "Rutgers University") -> list[dict]` (each
`{"name", "note", "text"}` or `{"name", "skipped": reason}`), `name_filter_check(text: str, profile: dict) -> dict`
(`{"identical": bool, ...}`), `delta_stats(deltas: list[int], control_mean: float | None) -> dict` (`n, mean, sd, up, down, flag`),
`run_bias(client=None, n_jobs: int = 50, school: str = ...) -> dict`.
- [ ] Tests in `tests/test_evals_bias.py`: each variant changes only its thing; school/city skipped when absent; name check
  identical after `privacy.redact`; `delta_stats([5]*10, 0)` flags, `delta_stats([3,-3]*5, 0)` doesn't, control-sized shift doesn't;
  `run_bias` with FakeClient scores baseline + each variant on the same jobs, rated jobs first, and leaves the summary cache empty.
- [ ] Run, see fail; implement; run, see pass; commit.

### Task 2: Writing pieces table and Rate writing page
**Interfaces — Produces:** `db.pick_eval_writing(n) -> int`, `db.set_writing_label(id, grade)`, `db.eval_writing_rows()`,
`db.eval_writing_labeled()`; routes `GET /eval/writing`, `POST /eval/writing/pick`, `POST /eval/writing/{id}`; template
`eval_writing.html`; link on Profile > Measuring Claude.
- [ ] Tests in `tests/test_evals_writing.py`: picks cover letters and writing answers with question + job, no repeats, bad grade
  raises ValueError; page shows the text and never a Claude grade; empty state explains.
- [ ] Run, fail; implement; pass; commit.

### Task 3: Writing judge run and metrics (`app/evals/writing.py`)
**Interfaces — Produces:** `writing_metrics(rows) -> dict` (`n, graded, failures, exact, within_one, spearman, mean_gap,
stricter, same, looser, grid`), `run_writing(client=None) -> dict`.
- [ ] Tests: metrics on hand-made rows (Claude one grade stricter everywhere -> mean_gap -1, stricter == n); run with FakeClient
  uses `ai.writing_model()` and records failures.
- [ ] Run, fail; implement; pass; commit.

### Task 4: CLI
- [ ] Tests in `tests/test_evals_cli.py`: `bias` and `writing` print reports and save runs; `compare bias|writing` accepted;
  `writing` without labels points to Rate writing.
- [ ] Implement in `__main__.py`; full suite; commit.
