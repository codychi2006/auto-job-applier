# AI usage and outcome tracking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Log every Claude call (tokens, cost, latency, failures, prompt version, job) and every application run, and show both on a Stats page.

**Architecture:** A new `app/metrics.py` owns prices, prompt versions, the job tag (thread-local), call logging and run tracking. `ai._call` logs each call; `ClaudeCodeClient` passes through Claude Code's usage and cost; `Slot.__setattr__` reports state changes to the run tracker; `/stats` renders `metrics.summary(days)`.

**Tech Stack:** Python 3.11, SQLite, FastAPI + Jinja2, pytest.

**Spec:** `docs/superpowers/specs/2026-12-13-ai-usage-and-outcomes-design.md`

## Global Constraints
- Local only: SQLite in `db.SCHEMA`; no new dependencies.
- Logging never raises into the caller: every metrics write is wrapped and swallowed.
- No per-call prompt or answer text in `ai_calls`; template text only in `prompt_versions`.
- Prices (USD per 1M tokens, input/output/cache read; cache write = 1.25 × input): opus-5-5 4/20/0.20, sonnet-5-5 2/10/0.10, haiku-5-5 0.10/0.50/0.01, fable-5-2 8/40/0.20.
- Prompt version = first 8 hex of sha256 of instructions + "\n" + guidance + "\n" + output schema JSON (sort_keys).

## Review Focus
- A model not in the price table (e.g. an old setting) → cost NULL, call still logged.
- Database not initialised (unit tests constructing `Slot` without `tmp_db`) → tracking silently does nothing.
- A slot that fails then is continued (`error` → `opening`) → same run row reopened, not a second application.
- A Claude call that raises (network, AIStop) → logged with ok=0 and error text, exception still propagates.
- Stats page with an empty database → renders zeros / "—", no division by zero.

---

### Task 1: metrics core: prices, prompt versions, call log, job tag

**Files:** Create `app/metrics.py`; Modify `app/db.py` (tables); Test `tests/test_metrics.py`

**Interfaces — Produces:**
- `cost_usd(model: str, input_tokens: int, output_tokens: int, cache_write: int = 0, cache_read: int = 0) -> float | None`
- `prompt_version(instructions: str, guidance: str, output_format) -> str`
- `log_call(*, purpose, model, backend, version, prompt_text, usage=None, cost=None, latency_ms, ok, error=None) -> None` (inserts `prompt_versions` row if new; job from `current_job()`)
- `for_job(job_id)` context manager; `with_job(job_id, fn) -> callable`; `current_job() -> int | None`

- [ ] Tests: `test_cost_opus` (1M in + 1M out on opus-5-5 == 24.0), `test_cost_cache` (cache_read 1M on sonnet-5-5 == 0.10, cache_write 1M == 2.5), `test_cost_unknown_model_none`, `test_version_changes_with_text` (8 chars, differs when instructions differ, same for same input), `test_log_call_tags_job` (inside `for_job(7)` row has job_id 7, and one prompt_versions row after two calls), `test_log_call_without_db_is_silent`.
- [ ] Run, see them fail; implement; run, pass; commit.

### Task 2: log every call in `ai._call`; Claude Code passes usage

**Files:** Modify `app/ai.py`, `app/claude_code.py`; Test `tests/test_metrics.py`, `tests/test_claude_code.py`

- `_call` times `parse` with `time.perf_counter`, reads `resp.usage` (input_tokens, output_tokens, cache_creation_input_tokens, cache_read_input_tokens; any may be missing), `resp.model` (fallback: requested model), `getattr(resp, "cost_usd", None)`, `getattr(resp, "duration_ms", None)`. Purpose = `output_format.__name__`. Backend = `"claude_code"` if client class is `ClaudeCodeClient` else `"api"`. Logs ok=0 with error for exceptions, refusal (`"refused"`), cut off (`"cut off"`).
- `ClaudeCodeClient._run` returns also `usage` (SimpleNamespace from `data["usage"]`), `model`, `cost_usd=data.get("total_cost_usd")`, `duration_ms=data.get("duration_ms")`.

- [ ] Tests: `test_call_logged_with_usage` (FakeClient output with usage → row with tokens, cost, purpose "FitScore", ok 1), `test_failed_call_logged` (client raising → AIError/RuntimeError propagates, row ok 0 with error), `test_refusal_logged`, `test_claude_code_usage_passed` (fake runner JSON with usage/total_cost_usd → logged cost equals it).
- [ ] fail → implement → pass → commit.

### Task 3: application runs and job tagging in the runner

**Files:** Modify `app/runner.py`, `app/metrics.py`, `app/main.py`; Test `tests/test_metrics_runs.py`

**Interfaces — Produces:** `metrics.on_state(slot, old: str | None, new: str) -> None`.
- `Slot.__setattr__`: when `state` changes, call `metrics.on_state` (swallowed).
- Tracker (in-memory `{job_id: {"row": id, "since": float|None}}` + `app_runs`): first non-`queued` state → insert row (started_at). `→ ready`: set ready_at if null, since = now. `ready →` other: review_s += now − since. `→ done`: outcome `submitted_by_app` if `slot.submitted` else `ready_for_you`; `→ error` `failed`; `→ manual` `manual`; `→ dropped` `dropped`; all set finished_at, pages=slot.page, auto_pages=len(slot.auto_pages). From a finished state to any active state: clear outcome/finished_at on the same row.
- Job tags: `Run._spawn(slot, fn, *args)` submits `metrics.with_job(slot.job_id, fn)`; replace the five `self._pool.submit` sites. Worker wraps each action in `for_job`. `save_review` and `tell` wrap in `for_job`. main.py's per-job Claude routes (feedback, cover letter, grade, draft) wrap in `for_job(job_id)`.

- [ ] Tests: `test_run_row_lifecycle` (Slot opening → ready (sleep-free: monkeypatch `metrics._now`) → filling → done with submitted → one row, outcome submitted_by_app, review_s as set), `test_failed_then_continued_same_row`, `test_spawn_tags_job` (call in pool task logged with job id).
- [ ] fail → implement → pass → commit.

### Task 4: `metrics.summary(days)` and the Stats page

**Files:** Modify `app/metrics.py`, `app/main.py`, `app/templates/base.html`; Create `app/templates/stats.html`; Test `tests/test_stats.py`

**Interfaces — Produces:** `summary(days: int | None) -> dict` with keys `ai` (calls, failures, failure_rate, cost, median_ms, p90_ms, cost_per_app), `by_purpose` / `by_version` (lists of dicts), `apps` (started, reached_submit, by_app, failed, median_min, median_review_min), `answers` (changed, confirmed, changed_share), `responses` (applied, interviewing, offer, rejected, interview_rate).
- Period filter: `at`/`started_at` ≥ now − days. Answers from `question_log` (`changed` / `changed`+`confirmed`). Responses from `jobs.status` with `applied_at` in period (all statuses that imply applied: applied, interviewing, offer, rejected). cost_per_app = cost of job-tagged calls / count of distinct tagged jobs.
- `/stats?days=7|30|all` (default 30) and a "Stats" nav link.

- [ ] Tests: `test_summary_empty` (all zeros, rates None), `test_summary_numbers` (seeded rows → expected cost, failure_rate, changed_share 0.25, interview_rate 0.5, by_version rows), `test_stats_page_renders` (TestClient GET /stats 200 contains "Cost per application").
- [ ] fail → implement → pass → commit; README section; full suite; PR.
