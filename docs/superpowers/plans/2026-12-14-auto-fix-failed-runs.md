# Diagnose and Fix Failed Runs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When an application run fails, the app captures the evidence, has Claude Code find and fix the cause in a
separate git worktree, checks the fix itself, and opens a GitHub PR; after C merges, Update app pulls, restarts and
offers Try again.

**Architecture:** Four new modules with injected process runners so tests need no git, `gh`, Claude or network:
`failures.py` (capture + storage + signature), `leaks.py` (what may not be pushed), `autofix.py` (setup check,
worktree, Claude Code run, checks, push, PR, one-at-a-time worker), `selfupdate.py` (behind/pull/restart/live).
`runner.py` and the job routes call `failures.capture`; `main.py` adds the Fixes page and routes.

**Tech Stack:** Python 3, FastAPI + Jinja2, SQLite, Playwright session (existing), `claude` CLI, `git`, `gh`.

**Spec:** `docs/superpowers/specs/2026-12-14-auto-fix-failed-runs-design.md`

## Global Constraints

- Repo is public: nothing pushed may hold C's name, email, phone or links, nor 40+ characters copied from the resume,
  saved writing answers, or the evidence page. Made-up test emails/phones are fine.
- Never push to `main`; branch `autofix/<YYYYMMDD>-<host>-<failure id>` from `origin/main`.
- Diff may only touch `app/`, `tests/`, `extension/`, `docs/`.
- Claude Code: tools Read, Edit, Write, Grep, Glob, Bash limited to running pytest with the app's Python;
  `--permission-mode dontAsk`, `--strict-mcp-config`, `--setting-sources project`, `--no-session-persistence`,
  no `ANTHROPIC_API_KEY` in env (reuse `claude_code._child_env`, `command_prefix`). Model: `ai.writing_model()`.
  Claude limit 30 min; app's own test run limit 15 min.
- Automatic mode: setting `autofix_auto` (default "1"), cap `autofix_cap` (default "3") per local day, automatic
  starts only; manual presses uncapped. One diagnosis at a time.
- Every started diagnosis marks its signature diagnosed. Failed fix: one correction round, then *couldn't fix*;
  worktree kept 7 days. Evidence kept 30 days.
- Restart exit code: `3`. `run.bat`/`run.sh` loop on it.
- Tests: no real `claude`/`git`/`gh`/network; inject `run=` callables. Every test uses its own data dir (conftest).

## Review Focus

1. Failure capture must never break or slow a run: tab closed, trace.log missing, DB error. `capture` swallows errors
   (test in Task 1).
2. Profile fields empty (new user) or very short first name ("Al"): the leak check must not flag everything or crash
   (test in Task 2).
3. Two failures with the same signature in one run while automatic mode is on: only one diagnosis starts (Task 4).
4. Update app while a run is in progress or with local edits: refused with a plain message, nothing pulled (Task 5).
5. Claude Code missing / not signed in / usage limit mid-diagnosis: status *couldn't fix* with the explained reason,
   automatic mode paused for the day on usage limit (Task 3/4).

---

### Task 1: Capture failures

**Files:**
- Create: `app/failures.py`
- Modify: `app/db.py` (SCHEMA: `failures` table), `app/runner.py` (`_fail`), `app/filler.py` (session `page_html`)
- Test: `tests/test_failures.py`

**Interfaces:**
- Produces:
  - table `failures(id INTEGER PRIMARY KEY, job_id INTEGER, at TEXT, host TEXT, fingerprint TEXT, message TEXT,
    note TEXT, signature TEXT, auto INTEGER DEFAULT 0, status TEXT DEFAULT 'new', summary TEXT, branch TEXT,
    pr_url TEXT, merge_sha TEXT, updated_at TEXT)`; statuses: `new, waiting, diagnosing, not_a_bug, unsure,
    fix_ready, merged, live, couldnt_fix`.
  - `failures.signature(host: str, fingerprint: str, message: str) -> str` (digits → `#`, text in “…” or "…" → `…`,
    whitespace collapsed, sha1 of `host|fingerprint|msg`, first 12 hex).
  - `failures.capture(job_id: int, message: str, *, host="", fingerprint="", html: str | None = None,
    note: str = "") -> int | None` — writes the row and `evidence_dir(id)` with `trace.jsonl`, `page.html` (raw;
    redaction happens in Task 3), `failure.json` (message, note, job url, host, fingerprint). Never raises.
  - `failures.evidence_dir(fid: int) -> Path` = `data_dir()/"failures"/str(fid)`.
  - `failures.job_trace(job_id: int) -> list[str]`: trace.log lines from the job's last `open` event onward that
    have `job == job_id`, plus lines without a `job` key between the first and last of those.
  - `failures.get(fid) -> dict | None`, `failures.latest_for_job(job_id) -> dict | None`,
    `failures.list_all(limit=200) -> list[dict]`, `failures.set_status(fid, status, **fields)`,
    `failures.diagnosed(signature) -> bool` (any row with that signature whose status is not `new`).
  - `failures.not_a_bug_message(message) -> bool`: True when the message starts with one of runner's
    `SITE_BLOCKED, POSTING_CLOSED, CAPTCHA_TIMEOUT, SIGNED_OUT, EMAIL_TROUBLE` prefixes (before any `{}`) or
    contains "usage limit".
  - Session method `page_html(job_id) -> str` in `filler.py`, `self.call(lambda ctx: self._page(job_id).content())`.
  - Hook: `failures.ON_CAPTURE: list[Callable[[int], None]]` called with the new id after capture (Task 4 registers).

- [ ] **Step 1: Write failing tests** in `tests/test_failures.py` (use `tmp_db`):
  - `test_signature_ignores_numbers_and_quotes`: `signature("a.com","fp","Couldn't find “Job 12”")
    == signature("a.com","fp","Couldn't find “Other 7”")`; differs when host differs.
  - `test_capture_writes_row_and_evidence`: write two trace lines for job 5 after an `open` for job 5 and one for
    job 6 to `trace.path()`; `fid = capture(5, "boom", host="a.com", fingerprint="fp", html="<p>x</p>")`;
    row status `new`; `evidence_dir(fid)/"trace.jsonl"` has exactly the 3 job-5 lines; `page.html` == "<p>x</p>".
  - `test_capture_never_raises`: monkeypatch `db.db` to raise; `capture(1, "x")` returns None.
  - `test_not_a_bug_messages`: `not_a_bug_message(runner.POSTING_CLOSED)` True; `"Couldn't read the page: x"` False.
  - `test_runner_fail_captures` : a `Run` with a fake session whose `snapshot_page` returns
    `{"host":"a.com",...}` and `page_html` returns "<html/>"; calling `_fail(slot, "bad")` leaves one failures row
    for the job with host `a.com` and `page.html` saved. Follow the fake-session pattern in `tests/test_runner.py`.
- [ ] **Step 2: Run** `python -m pytest tests/test_failures.py -q` — FAIL (module missing).
- [ ] **Step 3: Implement** `app/failures.py`, the table, `page_html`, and in `Runner._fail` after
  `_remember_failed_page`: take host/fingerprint from `_FAILED_AT.get(job_id)`, html from `session.page_html` when
  it exists (swallow errors), call `failures.capture`. Change `_remember_failed_page` to return nothing new.
- [ ] **Step 4: Run** the new tests plus `tests/test_runner.py tests/test_try_again.py` — PASS.
- [ ] **Step 5: Commit** `Capture failed runs with their trace and page`.

### Task 2: Leak check

**Files:**
- Create: `app/leaks.py`
- Test: `tests/test_leaks.py`

**Interfaces:**
- Produces: `leaks.find(added_text: str, profile: dict, private_texts: list[str]) -> list[str]` — plain-language
  reasons, empty when clean. Checks: profile `first_name`+`last_name` together, `last_name` alone when 3+ chars,
  `email`, the phone's 10 digits in any formatting (reuse `privacy._phone_pattern`), `linkedin/github/website`
  (reuse `privacy._link_pattern`); any 40-char window of whitespace-normalised text from `private_texts` (build a set
  of 40-char shingles from each private text at every word start; scan the added text's word starts).
  Reasons never quote the private value (say "your email", "40+ characters from your resume").
- `leaks.added_lines(diff: str) -> str`: `+` lines of a unified diff, without the `+++` headers.
- `leaks.private_texts() -> list[tuple[str, str]]`: (label, text) for default resume text, every saved answer
  (`questions.answer`) of 40+ chars.

- [ ] **Step 1: Failing tests:** `test_flags_profile_values` (email, "(631) 555-0199" vs profile "6315550199",
  linkedin URL without scheme); `test_allows_made_up_values` (`me@x.com`, `c@example.com` pass when profile email
  differs); `test_flags_copied_resume_text` (a 60-char sentence from a resume embedded in a test string);
  `test_empty_profile_and_short_names` (profile `{}` and first name "Al": no reasons for ordinary code);
  `test_reason_hides_value` (reason string doesn't contain the email).
- [ ] **Step 2:** run, FAIL. **Step 3:** implement. **Step 4:** run, PASS.
- [ ] **Step 5: Commit** `Leak check for fixes pushed to the public repo`.

### Task 3: Diagnose one failure (worktree, Claude Code, checks, PR)

**Files:**
- Create: `app/autofix.py`, `app/autofix_prompt.md` (the instructions given to Claude Code)
- Modify: `app/ai_models.py` (add `FixVerdict`)
- Test: `tests/test_autofix.py`

**Interfaces:**
- Consumes: Task 1 `failures.*`, Task 2 `leaks.*`, `privacy.redact`, `claude_code.find_claude/command_prefix/
  _child_env/_explain`, `config.ROOT`.
- Produces:
  - `FixVerdict(BaseModel)`: `kind: Literal["code_bug","not_a_bug","unsure"]`, `summary: str`, `cause: str`,
    `commit_message: str`, `pr_title: str`, `pr_body: str`.
  - `Run = Callable[[list[str]], subprocess.CompletedProcess]` style: `run(args, *, cwd, timeout, input=None,
    env=None) -> CompletedProcess` — default wraps `subprocess.run(capture_output=True, text=True,
    encoding="utf-8")`.
  - `autofix.setup_problems(run=_run) -> list[str]`: one line each for: `claude` missing; `git` missing; `gh`
    missing; `gh auth status` failing ("Run `gh auth login` in a terminal"); `git -C ROOT remote get-url origin` not
    containing `codychi2006/auto-job-applier`. Empty list = ready.
  - `autofix.redact_html(html: str, profile: dict) -> str`: drop `<script>`/`<style>` bodies, `value="…"` on
    inputs, textarea contents, then `privacy.redact`; cap 300 KB.
  - `autofix.diagnose(fid: int, run=_run, claude_run=None) -> str` — the status it ended in. Steps:
    1. status `diagnosing`; `git fetch origin main`; `git worktree add -b <branch> <data>/fixes/<fid>/repo
       origin/main`.
    2. Write redacted evidence to `<data>/fixes/<fid>/evidence/` (trace.jsonl via `privacy.redact` per line,
       page.html via `redact_html`, failure.json with note redacted).
    3. Python for tests: `sys.executable`, unless `requirements.txt` in worktree differs from `ROOT/requirements.txt`
       → `python -m venv <data>/fixes/<fid>/venv` + pip install, use that.
    4. Claude Code: `[*command_prefix(exe), "-p", "--output-format", "json", "--json-schema", schema, "--model",
       ai.writing_model(), "--append-system-prompt-file", prompt, "--add-dir", evidence, "--tools",
       "Read,Edit,Write,Grep,Glob,Bash", "--allowedTools", "Read", "Edit", "Write", "Grep", "Glob",
       f"Bash({py} -m pytest:*)", "--permission-mode", "dontAsk", "--strict-mcp-config", "--setting-sources",
       "project", "--no-session-persistence"]`, input = short task text naming the evidence folder and the test
       command, cwd worktree, timeout 1800, env `_child_env()`. Parse like `ClaudeCodeClient._run`
       (`structured_output` → `FixVerdict`); errors → `couldnt_fix` with `_explain` text.
    5. `not_a_bug`/`unsure` → that status with summary; clean up worktree; done.
    6. `code_bug`: `git -C wt add -A`; `git diff --cached` must be non-empty; paths outside allowed dirs → problem;
       `leaks.find(added_lines(diff), profile, texts + [evidence page text])` → problems; run `py -m pytest -q
       -p no:cacheprovider` (timeout 900) → nonzero is a problem (last 60 lines kept). Problems → one correction
       round: Claude Code again with `--resume`-free fresh call whose input lists the problems; repeat checks once.
       Still problems → `couldnt_fix` (summary = problems), keep worktree.
    7. Clean: `git commit -m <commit_message + trailer "Made by the app's Diagnose and fix from one failure on
       <host>.">`; `git push -u origin <branch>`; `gh pr create --repo codychi2006/auto-job-applier --base main
       --head <branch> --title <pr_title> --body <pr_body + footer> --assignee @me`; status `fix_ready`,
       `pr_url` = stdout last line, `branch`; remove worktree (`git worktree remove --force`), keep branch.
  - `autofix.cleanup_old(now=None)`: remove worktrees of `couldnt_fix` older than 7 days and evidence older than 30.
- The prompt file says: follow systematic debugging; first decide if this is a code bug (sites blocking, closed
  postings, CAPTCHAs, sign-ins C must do and wrong learned rules are not); for a bug, write a failing test using a
  small made-up page in `tests/fixtures/` or inline (never the evidence page whole, never names/emails/phones/answers
  from the evidence), fix, run the full suite with the given command; don't run git; the repo is public; write
  summary in plain words for a non-programmer.

- [ ] **Step 1: Failing tests** with a fake `run` recording calls and returning scripted results keyed by the
  command's first words, and a fake `claude_run` returning a `FixVerdict` dict and writing a file into the worktree
  path:
  - `test_setup_problems_lists_missing_gh_login` (gh auth status rc=1 → message contains "gh auth login").
  - `test_not_a_bug_stops_without_push` (no `git push` call; status `not_a_bug`; summary saved).
  - `test_code_bug_clean_opens_pr` (calls include `git push -u origin autofix/…`, `gh pr create … --base main`;
    status `fix_ready`; `pr_url` saved; never a push to `main`).
  - `test_leak_blocks_push_after_retry` (diff `+` line contains profile email both rounds → `couldnt_fix`, no push,
    claude called twice, summary says "your email").
  - `test_failing_tests_block_push` (pytest rc=1 twice → `couldnt_fix`).
  - `test_path_outside_allowed_blocked` (diff touches `run.bat` → problem).
  - `test_claude_usage_limit` (claude stdout `{"is_error":true,"result":"usage limit reached"}` → `couldnt_fix`,
    summary mentions usage limit).
  - `test_redact_html_drops_values` (`<input value="me@real.com">` and profile email gone; `<textarea>secret
    </textarea>` emptied).
- [ ] **Step 2:** run, FAIL. **Step 3:** implement. **Step 4:** run, PASS.
- [ ] **Step 5: Commit** `Diagnose a failure with Claude Code in a separate worktree and open a PR`.

### Task 4: Queue, automatic mode, UI

**Files:**
- Modify: `app/autofix.py` (worker), `app/main.py` (routes, profile save), templates `base.html`, `job.html`,
  `review.html`, `profile.html`; Create `app/templates/fixes.html`
- Test: `tests/test_autofix_web.py`

**Interfaces:**
- Produces:
  - `autofix.request(fid: int, auto: bool = False) -> str | None` — returns a refusal message or None. Refuses when
    `setup_problems()`; when auto: setting off, signature already diagnosed, `not_a_bug_message`, today's automatic
    count ≥ cap, or paused for today (`autofix_paused_on` == local date). Marks status `waiting` and puts it on a
    single worker thread (queue). Worker calls `diagnose`; on a usage-limit summary sets `autofix_paused_on`.
  - `autofix.on_capture(fid)` registered in `failures.ON_CAPTURE` at import: `request(fid, auto=True)`.
  - Setup check result cached 10 minutes (`autofix.setup_problems_cached()`), so capture never waits on `gh`.
  - Routes: `GET /fixes` (list, setup problems, settings echo); `POST /failures/{fid}/diagnose`;
    `POST /jobs/{job_id}/diagnose` (latest failure for the job, or capture one from `prep_error` with no page; form
    field `note`); `POST /fixes/{fid}/retry` (re-queues the job, as `/later/{id}/retry` without a note).
  - `/jobs/{id}/mark-failed` and `/review/{id}/check-again` also call `failures.capture(job_id, "C marked this run
    as failed" / "C said this job wasn't really done", note=form note)` (manual, no auto start).
  - Profile: section "Fixing failures": checkbox `autofix_auto` (hidden `autofix_auto_shown`, like `auto_submit`),
    number `autofix_cap` 0–20, setup problems listed.
  - Nav: `Fixes` link with a count of `fix_ready` rows (template global `fixes_waiting()`).
  - Job page: latest failure's status/summary/PR link and a Diagnose and fix form with a note box. For later row: a
    `Diagnose and fix` button when the job has a failure.

- [ ] **Step 1: Failing tests** (FastAPI `TestClient`, `tmp_db`, monkeypatch `autofix.setup_problems` and
  `autofix.diagnose`):
  - `test_auto_starts_once_per_signature` (two captures same signature with auto on → diagnose called once).
  - `test_auto_respects_cap_and_off` (cap 1 → second different signature not started; setting off → none).
  - `test_auto_skips_not_a_bug` (POSTING_CLOSED capture → not started).
  - `test_manual_ignores_cap` (POST `/failures/{id}/diagnose` with cap reached → started).
  - `test_usage_limit_pauses_today`.
  - `test_fixes_page_lists_status_and_pr_link` (row `fix_ready` with pr_url shows link; nav shows count 1).
  - `test_setup_problem_disables_buttons` (setup problems → `/fixes` shows the line, POST diagnose → 409 message).
  - `test_mark_failed_captures_with_note`.
  - `test_profile_saves_autofix_settings` (cap 21 → error).
- [ ] **Step 2:** run, FAIL. **Step 3:** implement. **Step 4:** run, PASS.
- [ ] **Step 5: Commit** `Fixes page, Diagnose and fix buttons and automatic mode`.

### Task 5: Update app, restart, live fixes, Try again

**Files:**
- Create: `app/selfupdate.py`
- Modify: `app/main.py`, `app/templates/fixes.html`, `run.bat`, `run.sh`, `README.md`
- Test: `tests/test_selfupdate.py`

**Interfaces:**
- Produces:
  - `selfupdate.RESTART_CODE = 3`.
  - `selfupdate.status(run=_run) -> dict`: `{"behind": int, "dirty": bool}` from `git fetch origin main`,
    `git rev-list --count HEAD..origin/main`, `git status --porcelain --untracked-files=no`.
  - `selfupdate.update(run=_run, busy: bool) -> str | None` — refusal message or None: refuses when `busy` ("Wait
    for the current run to finish."), dirty ("Your copy of the app has local changes…"), not behind. Runs
    `git pull --ff-only origin main`; if `requirements.txt` changed (compare bytes before/after) runs
    `sys.executable -m pip install -r requirements.txt`; failure → message with last lines.
  - `selfupdate.restart_soon(exit=os._exit, delay=1.0)`: thread that sleeps then `exit(RESTART_CODE)`.
  - `selfupdate.refresh_merged(run=_run)`: for `fix_ready` rows, `gh pr view <url> --json state,mergeCommit` (via
    `gh api repos/.../pulls/<n>`) → `merged` + `merge_sha`; for `merged` rows, `git merge-base --is-ancestor
    <sha> HEAD` rc 0 → `live`. Called when `/fixes` opens (errors ignored).
  - Routes: `POST /app/update` (busy = `runner.current()` has open slots) → refusal shown or restart page "Updating…
    the page reloads by itself" that polls `/status` until the server answers again.
  - `/fixes` shows Update app when behind, and for each `live` row the jobs with a failure of the same signature
    whose status isn't applied, each with Try again (`/fixes/{fid}/retry`).
  - `run.bat`: loop `:start` … `if %errorlevel%==3 goto start` (browser opened only on first start). `run.sh`:
    `while true; do uvicorn …; [ $? -eq 3 ] || break; done`.
  - README: "Diagnose and fix" section: setup (Git, `gh auth login`), what it does, privacy, the first manual pull.
- [ ] **Step 1: Failing tests:** `test_update_refuses_when_busy`, `test_update_refuses_dirty`,
  `test_update_pulls_and_installs_when_requirements_change` (fake run rewrites requirements.txt in a tmp ROOT on
  pull → pip called), `test_refresh_marks_merged_then_live`, `test_live_fix_offers_try_again_for_same_signature`,
  `test_restart_soon_exits_with_3` (fake exit records code).
- [ ] **Step 2:** run, FAIL. **Step 3:** implement. **Step 4:** run, PASS.
- [ ] **Step 5: Commit** `Update app: pull, restart, and offer Try again once a fix is live`.

### Task 6: Verify

- [ ] Run the full suite: `.venv/bin/python -m pytest -q -p no:cacheprovider` — all pass (compare to baseline).
- [ ] Start the app (`uvicorn app.main:app`) with a temp data dir; open `/fixes`, `/profile`, a job page; check
  they render and the setup check lists what's missing in this environment.
- [ ] Code review of the branch, fix findings, open the PR.
