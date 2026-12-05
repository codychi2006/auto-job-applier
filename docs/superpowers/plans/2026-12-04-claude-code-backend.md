# Claude Code Backend + Frugal Scoring Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let every Claude feature run through the user's Claude Code sign-in (`claude -p`), keep the API key as fallback, and make fit scoring cheap: free pre-score → top N → batches of 10 → trimmed input → Sonnet.

**Architecture:** `app/claude_code.py` provides a client object with the same `beta.messages.parse(**kw)` surface `app/ai.py` already calls, so `_call` is unchanged apart from model choice. `ai.get_client()` picks the backend from a setting. `app/prescore.py` is pure Python. Scoring moves to batched calls.

**Tech Stack:** Python stdlib `subprocess`, existing anthropic SDK, FastAPI/Jinja.

**Spec:** `docs/superpowers/specs/2026-12-04-claude-code-backend-design.md`

## Global Constraints

- `claude -p` flags: `--output-format json --json-schema <schema> --model <id> --system-prompt-file <tmp> --tools "" --disable-slash-commands --strict-mcp-config --setting-sources project --no-session-persistence`; prompt on stdin; cwd = a fresh empty temp dir. Never `--bare` (it ignores the subscription login).
- Result JSON: use `structured_output`; if absent or `is_error` true → `AIError` with the `result` text. "usage limit"/"rate limit" in text → message telling C they've hit their plan limit.
- Settings keys and defaults: `claude_connection`=`auto` (`auto|claude_code|api`), `score_model`=`claude-sonnet-5-5`, `writing_model`=`claude-opus-5-5`, `score_cap`=`50`, batch size constant `SCORE_BATCH = 10`, excerpt limit `1500` chars.
- Tests never spawn real `claude`: inject a fake runner.

## Review Focus

1. `claude` not installed / signed out / plan limit hit → plain message on the dashboard, no traceback. Test in Task 1.
2. Batch reply missing a job id or containing an unknown id → that job stays unscored; others saved. Test in Task 4.
3. Library/resume empty → pre-score still works (title keywords only), no crash. Test in Task 3.
4. Windows path with spaces in temp dir or prompt with quotes → passed safely (list args, stdin, file). Test in Task 1.
5. Switching default resume → resume summary regenerated, scores redone. Test in Task 4.

---

### Task 1: Claude Code client

**Files:** Create `app/claude_code.py`, `tests/test_claude_code.py`

**Interfaces:**
- Produces: `class ClaudeCodeClient(runner=subprocess.run, exe: str | None = None)` with attribute `beta.messages.parse(*, model, system, messages, output_format, **ignored) -> SimpleNamespace(stop_reason, parsed_output)`; `find_claude() -> str | None` (shutil.which); `ClaudeCodeError(AIError)`.
- `system` is the list of text blocks `ai._call` builds; joined with blank lines into the system prompt file. `messages[0]["content"]` goes to stdin. Schema = `output_format.model_json_schema()`.

- [ ] Step 1: failing tests: `test_builds_safe_command` (fake runner records args: contains `-p`, `--tools`, `""`, `--json-schema`, `--setting-sources project`, no `--bare`; cwd is an empty dir; stdin is the user text), `test_parses_structured_output`, `test_missing_structured_output_raises`, `test_usage_limit_message`, `test_not_installed_message`, `test_quotes_and_spaces_in_prompt_survive`.
- [ ] Step 2–5: FAIL → implement → PASS → commit `feat: Claude Code client`.

### Task 2: Backend selection, model settings, test connection

**Files:** Modify `app/ai.py`, `app/main.py`, `app/templates/profile.html`; Test `tests/test_backend.py`

**Interfaces:**
- `ai.get_client() -> client` by `claude_connection` (`auto`: Claude Code if `find_claude()` else anthropic). `ai.backend_name() -> "Claude Code" | "API key"`.
- `_call(..., model=None)`; scoring calls pass `score_model`, everything else `writing_model`.
- `ai.test_connection() -> str` (one tiny structured call; returns "Working: <backend>, model <m>" or raises AIError).
- Routes: `POST /profile` accepts `claude_connection`, `score_model`, `writing_model` (validated against allowed lists); `POST /test-connection` runs `test_connection` in background task `connection`.

- [ ] Step 1: failing tests: `test_auto_prefers_claude_code` (monkeypatch find_claude), `test_auto_falls_back_to_api`, `test_explicit_api`, `test_scoring_uses_score_model`, `test_profile_saves_connection_settings`, `test_profile_rejects_unknown_model`.
- [ ] Step 2–5: FAIL → implement → PASS → commit `feat: choose Claude connection and models`.

### Task 3: Free pre-score

**Files:** Create `app/prescore.py`, `tests/test_prescore.py`; Modify `app/db.py` (column `pre_score INTEGER`), `app/finder.py`, `app/templates/jobs.html`

**Interfaces:**
- `skill_terms(resume_text: str, library) -> set[str]` (library `skills` split on commas + resume tokens that match `KNOWN_SKILLS` list, lowercased).
- `pre_score(job, terms: set[str], keywords: list[str]) -> int` 0–100: share of a job's mentioned known skills that C has (70%) + title keyword hit (30%); jobs mentioning no known skills score on keywords only.
- `rescore_all() -> int` recomputes `pre_score` for every job (called after Find, resume upload/default change, library save/import).
- Jobs list ordering: `COALESCE(fit_score, -1) DESC, COALESCE(pre_score, -1) DESC`; show "~NN" for pre-score when no fit score.

- [ ] Step 1: failing tests: `test_skill_terms_from_library_and_resume`, `test_pre_score_ranks_matching_job_higher`, `test_pre_score_empty_library_uses_keywords`, `test_rescore_all_updates_rows`.
- [ ] Step 2–5: FAIL → implement → PASS → commit `feat: free local pre-score`.

### Task 4: Frugal batched scoring

**Files:** Modify `app/ai.py`, `app/ai_models.py`; Test `tests/test_batch_scoring.py`

**Interfaces:**
- Models: `BatchItem{job_id:int, score:int(0..100), reason:str, missing:list[str]}`, `BatchScores{items:list[BatchItem]}`, `ResumeSummary{summary:str}`.
- `requirements_excerpt(description: str, limit=1500) -> str` — start at the first heading matching `requirements|qualifications|what you('ll)? need|you have|skills|about you|who you are`, else start of text; cut at `limit`.
- `resume_summary(resume) -> str` — cached in `feedback` kind `resume_summary` per resume id (≤200 words: skills, experience level, education, standout work).
- `score_batch(jobs, summary, client=None) -> dict[int, BatchItem]` — ignores ids not in `jobs`.
- `score_new_jobs(job_ids, client=None) -> int` — candidates = unscored-for-this-resume jobs among `job_ids`, sorted by `pre_score` desc, first `score_cap`; chunks of `SCORE_BATCH`; per-chunk errors skipped (3 failed chunks in a row → raise); returns count scored.

- [ ] Step 1: failing tests: `test_excerpt_starts_at_requirements`, `test_excerpt_trims`, `test_batches_of_ten` (25 jobs → 3 calls), `test_cap_picks_highest_prescore`, `test_batch_ignores_unknown_and_missing_ids`, `test_summary_cached_per_resume`, `test_new_default_resume_rescores`. Update existing `tests/test_ai.py` scoring tests to the batched behavior.
- [ ] Step 2–5: FAIL → implement → PASS → commit `feat: batched scoring with trimmed input`.

### Task 5: Docs

**Files:** Modify `README.md`
- [ ] Step 1: README "Claude access" section: Option A Claude Code (install from claude.com/claude-code, run `claude`, `/login`; app auto-detects; Test connection on Profile; uses plan limits; batching keeps it light), Option B API key (`setx ANTHROPIC_API_KEY ...`), Windows PowerShell setup commands (`py -m venv .venv`, `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`, `.\run.bat`).
- [ ] Step 2: `pytest -q` all pass. Step 3: commit `docs: Claude Code setup and Windows steps`.
