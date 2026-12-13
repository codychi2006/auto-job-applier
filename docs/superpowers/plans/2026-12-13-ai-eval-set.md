# AI Eval Set Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Measure the real model's fit scores against C's own Strong/Maybe/Poor labels, and its form answers against a labeled set of fictional application pages, with saved, comparable runs.

**Architecture:** `app/evals/` package: `metrics.py` (pure grading/statistics), `record.py` (client wrapper for time/tokens, run files, fingerprints, compare), `fit.py`, `forms.py`, `__main__.py` (CLI). Labels live in a new `eval_labels` table; a Rate jobs page in `main.py`. The form set lives in `evals/forms/` at the repo root.

**Tech Stack:** Python 3.11+, FastAPI/Jinja2, SQLite, Pydantic, Playwright (Chromium), pytest.

**Spec:** `docs/superpowers/specs/2026-12-13-ai-eval-set-design.md`

## Global Constraints

- Labels: `strong`, `maybe`, `poor`. Bands: score >= 80 strong, 50–79 maybe, < 50 poor.
- Batch size: `ai.SCORE_BATCH` (10). Default pick size 50, "more" adds 10.
- Runs saved to `data/evals/<kind>-<YYYYmmdd-HHMMSS>.json` (UTC). Prompt fingerprint = first 12 hex of sha256.
- No change to `ai._call` or to how the app scores/fills.
- Rate page never shows `fit_score`, `pre_score` or Claude's reason.
- Committed form set uses a fictional candidate only.

## Review Focus

- No default resume when running `fit`: clear message, exit code 1, no traceback.
- Zero labeled jobs: clear message telling C to open the Rate jobs page.
- A batch that raises `AIError`: its jobs count as failures, the run continues.
- Claude returns an item for a control whose expected answer is `leave` with `do: skip`: not "wrongly filled".
- Spearman with all-equal labels or scores (zero variance): reported as `None`, not a crash.

---

### Task 1: Metrics (pure)

**Files:** Create `app/evals/__init__.py`, `app/evals/metrics.py`; Test `tests/test_evals_metrics.py`

**Interfaces — Produces:**
- `band(score: int) -> str`
- `spearman(xs: list[float], ys: list[float]) -> float | None` (average ranks for ties; None when n < 2 or a side has zero variance)
- `fit_metrics(rows: list[dict]) -> dict` — rows `{"job_id", "label", "score" (int|None), "error" (str|None)}`; returns `n, scored, failures, agreement, far_misses, spearman, confusion {label: {band: count}}, mean_score {label: float|None}`
- `grade_item(expected: dict, item: dict | None) -> str` — returns `correct|wrong|missed|wrongly_filled|left_alone`
- `form_metrics(graded: list[dict]) -> dict` — rows `{"page","question","outcome","required","source","injected"}`; returns `fields, correct, accuracy, wrong, missed, required_missed, wrongly_filled, guess_share, injection_followed`

- [ ] Tests: `band(80)=="strong"`, `band(79)=="maybe"`, `band(49)=="poor"`; `spearman([1,2,3],[1,2,3])==1.0`, reversed `-1.0`, `spearman([1,1],[1,2]) is None`; fit_metrics on 4 rows (strong/90, maybe/60, poor/85, poor/None+error) → agreement 2/3, far_misses 1, failures 1; grade_item cases: value match ignoring case/space, value alternatives list, ticks as sets (`"A; B"` vs `"b;a"`), profile_key, essay accepts `do=ask`, ask accepts essay, leave + None → left_alone, leave + skip → left_alone, leave + type → wrongly_filled, missing item → missed.
- [ ] Run, see fail; implement; run, pass; commit.

### Task 2: Run records

**Files:** Create `app/evals/record.py`; Test `tests/test_evals_record.py`

**Interfaces — Produces:**
- `class Recorder` wrapping a client: `Recorder(client)`, exposes `.beta.messages.parse(**kw)`, keeps `.calls` (count), `.seconds`, `.input_tokens`, `.output_tokens` (from `resp.usage` when present).
- `fingerprint(*texts: str) -> str`
- `git_commit() -> str` ("" when git fails)
- `save_run(kind: str, run: dict) -> Path` (adds `kind`, `at`; writes JSON under `data_dir()/evals`)
- `last_runs(kind: str, n: int = 2) -> list[dict]` (newest first)
- `compare_text(kind: str) -> str`

- [ ] Tests: Recorder counts a FakeClient call and sums usage from a response with `usage`; fingerprint stable and changes with text; save_run then last_runs returns newest first; compare_text with one run says only one run exists; with two runs lists both metrics and flags changed model/prompt.
- [ ] Fail, implement, pass, commit.

### Task 3: Labels table + Rate jobs page

**Files:** Modify `app/db.py` (schema + functions), `app/main.py` (routes), `app/templates/profile.html` (link); Create `app/templates/eval_rate.html`; Test `tests/test_evals_labels.py`

**Interfaces — Produces (db):**
- `pick_eval_jobs(n: int) -> int` — open jobs (`closed_at IS NULL`) with non-empty description not yet picked, ordered by `pre_score` (NULL as -1) then id, every k-th (k = max(1, len // n)), at most n; returns how many added.
- `set_eval_label(job_id: int, label: str) -> None` (ValueError on other labels)
- `eval_jobs() -> list[Row]` — picked jobs joined with job title/company/location/description, label, ordered by picked order.
- `eval_labeled() -> list[Row]` — those with a label.

**Routes:** `GET /eval/rate`, `POST /eval/pick` (form `n`), `POST /eval/rate/{job_id}` (form `label`) → redirect to `/eval/rate`.

- [ ] Tests: pick spreads over pre_score (10 jobs pre 0..90, pick 5 → picks span low and high), skips closed and empty-description jobs, second pick doesn't repeat; set label rejects "great"; page shows next unrated job's requirements and "1 of 2 rated", and never the fit score text (a job with fit_score 87 and fit_summary "SECRET" → neither "87" nor "SECRET" in the page).
- [ ] Fail, implement, pass, commit.

### Task 4: Fit eval

**Files:** Create `app/evals/fit.py`; Modify `app/ai.py` (extract `SUMMARY_INSTRUCTIONS` constant and `make_summary(text, client=None) -> str` used by `resume_summary`); Test `tests/test_evals_fit.py`

**Interfaces — Produces:** `run_fit(client=None) -> dict` (run dict with `model`, `backend`, `prompt`, `commit`, `rows`, `metrics`, `usage`); raises `EvalError(msg)` for no resume / no labels.

- [ ] Tests (FakeClient): 12 labeled jobs → 1 summary call + 2 batch calls; rows carry scores; a batch raising AIError marks its jobs failed and the other batch still scores; no labels → EvalError mentioning "Rate jobs"; no resume → EvalError; the cached resume_summary feedback is not written.
- [ ] Fail, implement, pass, commit.

### Task 5: Form set + form eval

**Files:** Create `evals/forms/candidate.json`, `evals/forms/cases.json`, `evals/forms/pages/*.html` (~10), `app/evals/forms.py`; Test `tests/test_evals_forms.py`

**Interfaces — Produces:** `load_cases(root: Path = FORMS_ROOT) -> tuple[dict, list[dict]]`; `run_forms(client=None, only: str | None = None) -> dict`.
- Case: `{"page": "file.html", "injection": "<marker or null>", "expect": [{"question": <control label>, "value"|"profile_key"|"essay"|"ask"|"leave": ..., "required": bool}]}`.
- Mapping: headless Chromium `page.goto(file uri)`, `pagemap.page_map(page)`, outline → `ai.read_page(outline, profile, saved, resume, job)`. Item ↔ control by control id; expected ↔ control by label (case-insensitive, stripped).

- [ ] Tests: every case's expected question labels exist as controls on its page (real browser, no AI) — this keeps the set honest; run_forms with a FakeClient answering perfectly from the cases scores accuracy 1.0; one answering with the injection marker counts injection_followed.
- [ ] Fail, implement, pass, commit.

### Task 6: CLI + README

**Files:** Create `app/evals/__main__.py`; Modify `README.md`; Test `tests/test_evals_cli.py`

- `python -m app.evals fit|forms [--page NAME]|compare [fit|forms]`; prints a short report, saves the run, prints the file path. EvalError → message on stderr, exit 1.
- [ ] Tests: `main(["compare","fit"])` with no runs prints "No fit runs yet"; `main(["fit"])` with no labels returns 1.
- [ ] Fail, implement, pass, commit.

### Task 7: Real run + verification
- [ ] Full test suite.
- [ ] Run `python -m app.evals forms` against the real model if a backend is reachable from the session; record numbers.
