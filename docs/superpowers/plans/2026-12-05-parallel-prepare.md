# Prepare Several Applications at Once: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A rolling run keeps n applications preparing in the background (opened, looked up, prefilled as far as possible), and C reviews one form at a time with only its open items.

**Architecture:** A new `app/runner.py` owns one in-memory `Run`.
- A worker thread opens jobs one at a time through the existing `BrowserSession`.
- Each job's question lookups go to a thread pool.
- When a job's lookups finish, the worker prefills its tab and marks it ready.
- Saving a review records answers, fills the tab, frees the slot and carries new answers into the other forms.

A single semaphore in `ai._call` caps concurrent Claude calls app-wide.

**Tech Stack:** Python 3.11, FastAPI + Jinja2, SQLite, Playwright sync (existing). No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-05-parallel-prepare-design.md`

## Global Constraints

- Never click Submit. Never fetch LinkedIn, Indeed, Handshake or Glassdoor (`is_blocked`).
- Answer memory rules stay exact:
  - 3 confirms in a row make a short answer automatic;
  - a change or a cancel resets the count;
  - writing answers are never automatic;
  - every answer is recorded (`answers.record`).
- Answers not yet confirmed 3 times may be typed in early **only** into text and textarea fields. For select, radio and checkbox fields, they are pre-selected on the review page only.
- Run size n is 1–10 (the existing `quick_batch` setting). The Profile setting `parallel_lookups` is 1–5, default 3.
- A slot frees when C saves that form's review. Manual or failed jobs don't hold a slot.
  - Manual jobs: `apply_mode = manual`.
  - Failed jobs: the reason is stored in `jobs.prep_error`.
  - Both appear in "For later".
- The quick queue excludes jobs in the active run and jobs with a non-empty `prep_error`.
- One active run at a time. Stop prepares nothing new; forms already ready stay reviewable.
- Windows users; no new dependencies.

## Review Focus

1. **Browser window closed mid-run.** Jobs whose tab vanished become errors with the message "The tab was closed. Prepare it again." The run keeps going with the next jobs.
2. **The same new question appears in two forms of one run.** After C answers it in form 1, form 2's review shows it as saved (prefilled when it's a text field). Only one question row exists.
3. **C typed into the tab, then skipped that item in review.** C's typing stays. Only a field that still holds the prefilled value is cleared.
4. **A lookup hits `AIStop` (usage limit or signed out).** Remaining lookups use no Claude, the run continues, and `/review` shows the reason once.
5. **n is larger than the queue, or the queue runs out.** The run ends by itself, and forms that are ready stay reviewable. Starting another run while one is active redirects to `/review` with a message.

---

### Task 1: Shared Claude limit and database prep

**Files:**
- Modify: `app/ai.py` (`_call`, new `_gate`)
- Modify: `app/db.py` (connect timeout, `prep_error` migration)
- Modify: `app/main.py` (profile POST), `app/templates/profile.html`
- Test: `tests/test_parallel.py` (new), `tests/test_web.py`

**Interfaces:**
- Produces:
  - `ai.parallel_limit() -> int`: the setting `parallel_lookups`, clamped to 1–5, default 3.
  - `ai._call` acquires the gate around `client.beta.messages.parse`.
  - Column `jobs.prep_error TEXT`.

- [ ] **Step 1: Write failing tests**

```python
def test_claude_calls_never_exceed_limit(tmp_db):
    tmp_db.set_setting("parallel_lookups", "2")
    # FakeClient whose parse() blocks on a threading.Event and tracks the current/max concurrent count
    # start 6 threads calling ai._call(...); release; assert max_seen == 2

def test_parallel_limit_default_and_clamp(tmp_db):
    assert ai.parallel_limit() == 3
    tmp_db.set_setting("parallel_lookups", "9"); assert ai.parallel_limit() == 5

def test_prep_error_column_migrates(tmp_path, monkeypatch):  # v1-shaped jobs table without prep_error → init_db adds it

def test_profile_saves_parallel_lookups(client, tmp_db):  # POST 4 saved; POST "x" or 0 rejected with 400
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_parallel.py tests/test_web.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
  - The gate is a module-level `threading.BoundedSemaphore`, rebuilt under a lock when `parallel_limit()` changes. Rebuild only between acquisitions: compare the stored size each call.
  - Change `sqlite3.connect(db_path(), timeout=30)`.
  - Add `("jobs","prep_error","TEXT")` to MIGRATIONS and to SCHEMA.
  - Add a "Parallel Claude lookups" number input to Profile.
- [ ] **Step 4: Run** the full suite. Expected: all pass.
- [ ] **Step 5: Commit** `feat: shared limit on parallel Claude calls`.

### Task 2: Prefill, read back and clear in the browser

**Files:**
- Modify: `app/filler.py`
- Test: `tests/test_filler.py` (uses the existing headless `page` fixture and form fixtures)

**Interfaces:**
- Consumes: `FillPlan`, `PlanQuestion`, `answers.Lookup(question_id, kind, answer, auto)`.
- Produces:
  - `prefill_values(plan: FillPlan) -> dict[str, str]`. This is a pure function returning selector → value for:
    - `plan.known`;
    - auto lookups;
    - non-auto saved short answers on text or textarea fields;
    - writing lookups with a previous answer.
    - Never no-memory questions, and never non-auto answers on select, radio or checkbox fields.
  - `read_values(page, fields: list[Field]) -> dict[str, str]`: current values of text, textarea and select fields.
  - `clear_values(page, fields: list[Field]) -> None`: empties text and textarea fields.
  - `BrowserSession.prefill_job(job_id, plan, values, resume_path) -> None`: fills `values` and uploads the resume. No cover letter, no highlight.
  - `BrowserSession.read_job(job_id, fields) -> dict` and `BrowserSession.clear_job(job_id, fields) -> None`. Both raise `RuntimeError("The tab was closed. Prepare it again.")` when the tab is gone. `fill_job` uses the same message.

- [ ] **Step 1: Write failing tests**

```python
def test_prefill_values_rules():
    # text field with saved non-auto short answer → included; select with saved non-auto → excluded;
    # select with auto → included; writing with previous answer → included; no_memory → excluded; known profile → included

def test_read_and_clear_values(page):  # load forms/greenhouse.html, page.fill a text field, read_values returns it, clear_values empties it

def test_prefill_job_never_clicks_submit(page, tmp_path)  # reuse the submit-counter pattern from test_fill_never_clicks_submit
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_filler.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** `prefill_job` reuses `fill(page, plan, values, resume_path)`.
- [ ] **Step 4: Run** the full suite. Expected: all pass.
- [ ] **Step 5: Commit** `feat: prefill, read back and clear form fields`.

### Task 3: The rolling run

**Files:**
- Create: `app/runner.py`
- Modify: `app/main.py` (move the body of `apply_answers` into the runner; `quick_queue` excludes run jobs and `prep_error`)
- Test: `tests/test_runner.py` (new)

**Interfaces:**
- Consumes:
  - `filler.session()` (`open_job`, `prefill_job`, `read_job`, `clear_job`, `fill_job`);
  - `filler.plan_fill`, `filler.prefill_values`;
  - `answers.lookup`, `answers.record`, `answers.rule_kind`;
  - `ai.AIStop`, `ai.parallel_limit`.
- Produces (`app/runner.py`):
  - `class Slot`: `job_id`, `state`, `plan`, `prefilled: dict`, `error: str | None`. The state is one of queued, opening, looking up, prefilling, ready, filling, done, manual, error.
  - `class Run(size, next_job: Callable[[set[int]], Row | None], lookup, profile, resume_path, session=filler.session)`:
    - `.start()`, `.stop()`;
    - `.snapshot() -> dict`: `slots` (list of dicts), `active`, `notice`, `stopped`;
    - `.next_ready() -> int | None`;
    - `.save_review(job_id, form: dict, cover_path=None) -> None`;
    - `.job_ids() -> set[int]`.
  - Module helpers: `current() -> Run | None`, `start_run(size, ...) -> Run` (raises `RunBusy` if one is active), `close()`.
  - "Active" means not stopped and either the queue may still have jobs or any slot is not yet done, manual or error.

Behaviour the tests pin:
- The worker keeps `size` slots in states opening through ready, pulling with `next_job(exclude=run ids)`.
- Opening is sequential on the worker. Lookups for each question are submitted to a `ThreadPoolExecutor(max_workers=ai.parallel_limit())`.
- When all of a job's lookups are done, it is prefilled through `session.prefill_job` and becomes ready.
- `open_job` returning None makes the slot manual (`apply_mode='manual'`). An exception makes it error (`prep_error` set). Neither holds a slot.
- A lookup raising `AIStop` sets `notice` to the error text once. Later lookups use `answers.lookup(..., matcher=lambda t, c: None, classifier=answers.rule_kind)`.
- `save_review` does the following:
  - It records exactly as today's `apply_answers` does: new, confirmed, changed, cancelled, auto, and drafted.
  - For skipped items that were prefilled, it calls `read_job` and clears only the fields whose current value equals the prefilled value.
  - It calls `fill_job` with the answers that differ from the prefilled ones, plus the cover letter.
  - It sets the job's status to "ready" and the slot to done.
  - It carries answers forward: every other slot in the ready state re-runs the no-AI lookup for its questions without a saved answer, then prefills any new text values.

- [ ] **Step 1: Write failing tests**, using a fake session (records calls; `open_job` returns fields, or None, or raises) and a fake `next_job` over a list. Wait on the state with a helper that polls `snapshot()` for up to 2 s.

```python
def test_keeps_n_in_progress_and_refills_after_review(tmp_db)  # 5 jobs, size 2 → 2 ready; save_review(first) → third becomes ready
def test_manual_and_error_go_to_later_without_holding_slot(tmp_db)  # job A manual, B raises → both later, C and D ready with size 2; prep_error stored for B
def test_prefill_uses_prefill_values(tmp_db)  # fake session.prefill_job receives prefill_values(plan)
def test_lookups_run_in_parallel(tmp_db)  # lookup blocks on Event; with parallel_lookups=3 and 6 questions, 3 run at once
def test_stop_error_switches_to_no_ai(tmp_db)  # first lookup raises AIStop("limit") → notice == "limit"-containing text; run still reaches ready
def test_save_review_records_like_before(tmp_db)  # new/confirmed/cancelled actions and drafted set match old apply_answers behaviour
def test_skip_clears_only_untouched_prefill(tmp_db)  # read_job returns edited value for one, prefilled for another → clear_job gets only the untouched one
def test_answer_carries_to_other_ready_form(tmp_db)  # same new question in two jobs; save first → second slot's lookup has answer, prefill_job called again with it; one row in questions
def test_closed_tab_marks_error_and_continues(tmp_db)  # prefill_job raises RuntimeError("The tab was closed…") → slot error, next job opens
def test_queue_runs_out_run_ends_ready_stays(tmp_db)  # 1 job, size 3 → ready; snapshot active True until reviewed, then False
def test_start_while_active_raises(tmp_db)
def test_quick_queue_excludes_run_and_prep_error(tmp_db)
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_runner.py -q`. Expected: FAIL (no module).
- [ ] **Step 3: Implement `app/runner.py`.** One `threading.Lock` guards the slots. The worker wakes on a `threading.Condition` when a slot frees or the run stops. Browser calls are made from the worker or from the request thread, never from pool threads: pool threads only do lookups.
- [ ] **Step 4: Run** the full suite. Expected: all pass.
- [ ] **Step 5: Commit** `feat: rolling run that keeps n applications prepared`.

### Task 4: Review pages and wiring

**Files:**
- Modify: `app/main.py`
- Create: `app/templates/review.html`, `app/templates/review_form.html`, `app/templates/_questions.html` (the question widgets extracted from `questions_before.html`)
- Modify: `app/templates/quick.html`, `app/templates/base.html` (nav "Review"), `app/templates/questions_before.html` (uses the partial, or is removed if unused)
- Test: `tests/test_web.py`, `tests/test_quick.py`

**Interfaces:**
- Consumes: `runner.start_run`, `runner.current`, `Run.snapshot`, `Run.save_review`, `Run.next_ready`, `runner.RunBusy`.
- Produces these routes:
  - `POST /quick/start` (form: `min_score`, `batch`) starts a run whose `next_job` returns the first of `quick_queue(min_score)` not excluded, then redirects to `/review`.
  - `POST /jobs/{id}/prepare`:
    - a manual job keeps today's manual page;
    - a job already in the run redirects to `/review/{id}`;
    - with an active run, the job is appended to the run's queue;
    - otherwise it starts a size-1 run for that job.
    - In every case except manual, it redirects to `/review/{id}`.
  - `GET /review` lists the run with one row per slot (state, error, Review link when ready), the notice, a Stop button, and "For later": jobs with `apply_mode='manual'` or `prep_error`, each with Try again.
  - `GET /review/{id}` shows a waiting page that auto-refreshes until the job is ready, then the open items via `_questions.html`. A "confirm" badge marks prefilled non-auto items.
  - `POST /review/{id}` saves the review, then redirects to `/review/{next_ready}` or `/review`.
  - `POST /run/stop`.
  - `POST /later/{id}/retry` clears `prep_error` and redirects to `/quick`.
  - `GET /run/state` returns the JSON snapshot. The review pages poll it every 2 s and reload when it changes.
- Remove `POST /quick/next` and `POST /apply`. Their tests are rewritten for the new routes, with a ledger ruling.

- [ ] **Step 1: Write failing tests** with `FakeSession` extended with `prefill_job`, `read_job` and `clear_job`.

```python
def test_prepare_then_review_records_answers(client, tmp_db, monkeypatch)  # replaces test_prepare_then_apply_records_answers; same assertions via /review/{id}
def test_fourth_time_short_answer_is_automatic(...)  # same loop via prepare + POST /review/{id}; 5th shows "Auto: Yes"
def test_quick_start_opens_n(tmp_db, monkeypatch)  # replaces test_quick_next_opens_batch: opened == ["a","e"] with batch 2
def test_review_page_lists_states_and_later(client, tmp_db, monkeypatch)
def test_review_save_goes_to_next_ready(client, tmp_db, monkeypatch)
def test_start_while_active_redirects_with_message(client, tmp_db, monkeypatch)
def test_retry_clears_prep_error(client, tmp_db)
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_web.py tests/test_quick.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** the routes and templates. Update the quick page copy: "Keeps N applications filled and ready for review; new ones start as you finish reviews."
- [ ] **Step 4: Run** the full suite. Expected: all pass.
- [ ] **Step 5: Update the README** "Quick lane" section to describe the run, Review page, For later and the Parallel Claude lookups setting. Then commit `feat: review forms one at a time while others prepare`.
