# Diagnose and fix failed runs: design

## Why

Today, when an application run goes wrong, C downloads `trace.log`, sends it to a Claude thread, and waits while that
thread finds the cause, writes a failing test, fixes the code and opens a PR (PR 94, "Fix trace8", is the latest
example). C wants the app to do that loop itself: when a run fails, look into why and produce the fix right away,
so C is no longer the go-between.

## Goals

- Every failed job gets **Diagnose and fix**. An optional automatic mode starts it on new failures.
- Diagnosis follows the project's own way of working: find the root cause first, write a test that fails, fix the
  code, run the whole test suite.
- A fix arrives as a **GitHub pull request** on `codychi2006/auto-job-applier`, which C reviews and merges like any
  other (C's choice).
- After merging, one click updates the running app, restarts it and re-queues the jobs that failed that way.

## Non-goals

- Fixing learned rules. Those already have Forget, Fix with Claude, and Try again with Claude.
- Fixing failures that aren't code bugs, such as a CAPTCHA, a site that blocks the app's browser, a closed posting,
  a sign-in C has to do, or a Claude usage limit. Diagnosis says so and stops.
- Merging. Only C merges. The app never pushes to `main`.

## Anti-goals (a failure even if it works)

- **The app changes its own running code without C's approval.** The fix is made in a separate copy of the code and
  reaches the running app only through a merged PR and Update app.
- **Personal data in the public repo.** The repo is public. Nothing pushed may hold C's name, email, phone, links,
  address, typed answers, resume text, or a saved page copied whole. Tests use small made-up pages that copy the
  shape of the problem. Company and site names are fine, as earlier PRs already name them.
- **A fix fitted to one failure that breaks other sites** (the "Oracle guess" problem). The whole suite must pass,
  and the PR says plainly what one failure it was built from.
- **Runaway cost.** Each failure is looked at once, there's a daily cap, and only one diagnosis runs at a time.

## Approaches considered

- **A. Claude Code on C's PC (chosen).** The app starts Claude Code with file and shell tools in a separate git
  worktree, hands it the failure's evidence, and pushes the result with C's own GitHub sign-in. Evidence stays on
  the PC except what Claude puts into the code. It runs on C's Claude plan, like scoring. It needs Git and `gh`
  signed in once.
- **B. A Claude GitHub Action fixes it from an issue.** Nothing runs on the PC, but the issue would make the trace
  public (which jobs C applied to, what the pages said) and it bills an API key. Ruled out.
- **C. Fix in the app with no GitHub ("Apply and restart").** This needs no GitHub setup, but local fixes drift from
  `main`, where the other threads' PRs land. C chose PRs instead.

## How it works (decided)

### 1. Capturing a failure

When the runner records a failure (`Runner._fail`, which also covers the stops for a page the app doesn't
recognize, via `_pause`), the app also saves, under `data/failures/<failure id>/`:

- the job's trace lines for this run (from its last `open` event for the job onward)
- the failing page's HTML from the tab, when the tab is still open (as the extension's Save page does)
- the failure message, the job's URL and host, and the page fingerprint (already computed in
  `_remember_failed_page`)

It also adds a `failures` row with: id, job id, time, host, fingerprint, message, **signature**, status, and fields
for the outcome (summary, branch, PR URL). The signature is the host, the page fingerprint and the message with
numbers and quoted text taken out. Two failures with the same signature are the same problem.

CAPTCHA waits are not failures. The same capture happens when C presses **Mark last run as failed** or **Check
again** on a job (without page HTML when no tab is open). Those are the "it
said done but wasn't" cases, like the Oracle one in PR 94. C can add a short note there on what went wrong, which
goes to Claude.

### 2. Starting a diagnosis

- **Diagnose and fix** shows on the job page and on the For later entry of a failed job.
- **Automatic mode** is a Profile setting, under a new "Fixing failures" section: *Diagnose new failures by
  themselves*, with a daily cap (default 3). It's on by default once the setup check passes.
- Automatic mode skips a failure whose signature was already diagnosed, and failures the runner already knows aren't
  bugs (site blocked, posting closed, CAPTCHA wait, usage limit, a sign-in C must do).
- Every diagnosis that starts, whatever its result, marks its signature as diagnosed and counts against the daily
  cap (automatic ones only; C's own presses aren't capped). C can always press **Diagnose and fix** again by hand.
- Diagnosis always uses Claude Code, even when the Claude connection is set to API key, and draws on the same plan
  usage as scoring. A usage-limit answer stops automatic mode for the day and says so on the Fixes page.
- Only one diagnosis runs at a time; others wait in order. It runs in a background thread and doesn't hold up runs.

### 3. Setup check

Profile shows whether it can work: Claude Code found (`claude_code.find_claude`), `git` and `gh` found, `gh auth
status` signed in with push access to the repo, and the app's folder is a git clone of that repo. A missing piece
gets a one-line fix (for example "Run `gh auth login` in a terminal"). The buttons stay off until all pass.

### 4. The diagnosis itself

1. `git fetch origin main` and add a worktree at `data/fixes/<failure id>/repo` on a new branch
   `autofix/<date>-<host>-<short id>` from `origin/main`, so the fix is against the latest code, not the possibly
   older running copy.
2. Write the evidence into `data/fixes/<failure id>/evidence/`, outside the worktree, after running it through
   `privacy.redact` with the Profile. Page HTML also has input values and text inside form boxes removed.
3. Run Claude Code non-interactively (`claude -p`) in the worktree, with the evidence folder added as a readable
   folder. Tools: read and search anywhere in the worktree and evidence, edit and write only under `app/`, `tests/`,
   `extension/` and `docs/` of the worktree (`--permission-mode dontAsk`). **No shell**: the page comes from a job
   site and could carry instructions, so Claude can't run anything. No MCP servers, no user settings (as
   `claude_code.py` already does). Model: the app's writing model. Time limit: 30 minutes.
   *(Changed after the final code review: the first version let Claude run pytest, which let it run any code it
   wrote with C's GitHub sign-in.)*
4. The prompt tells it to follow systematic debugging and test-driven development as the threads do: decide whether
   this is a code bug at all; if so, find the root cause, write a failing test using a small made-up page (never the
   evidence page copied whole, never personal details), fix it, and run the full suite. It returns a structured
   verdict: `kind` (code bug / not a code bug / couldn't tell), `summary` (plain words, for C), `cause`, and the
   commit message and PR description it proposes.
5. **The app checks, not Claude's word:**
   - the added lines may not call code that runs programs, reaches the network, evaluates strings or deletes files
     (`subprocess`, `os.system`, `socket`, `requests`, `httpx`, `urllib`, `eval`, `exec`, `importlib`, ...); such a
     change is never run and ends as *couldn't fix*
   - it runs the full test suite itself in the worktree, which must pass. The run has no GitHub or git sign-ins:
     tokens are removed from its environment, and it gets an empty home folder and no system or global git config
   - the commit message and the PR's title and body get the same personal-details check as the code
   - the diff's added lines must not contain C's name, email, phone or links (Profile), nor any run of 40+
     characters copied from C's resume, saved writing answers, or the evidence page. Made-up emails and phone numbers
     (`me@x.com`, `c@example.com`), which the tests already use, are fine. *(Builder's call: location and school
     are left out of the check, as they are ordinary words in tests.)*
   - the diff must touch only `app/`, `tests/`, `extension/` and `docs/`
   If a check fails, the app gives Claude the failing output once more in the same session to correct it. If it
   still fails, nothing is pushed, the failure shows *couldn't fix* with the reason, and the worktree is kept for 7
   days so C can look at it.
   - Tests run with the app's own `.venv`. If `requirements.txt` on `origin/main` differs from the running copy's,
     the app makes a separate venv for that fix rather than changing the running app's packages. The whole suite
     runs, including the browser tests (Chromium is already installed for the app), with a 60-minute limit apart
     from Claude's 30.
6. The app commits, pushes the branch with C's git sign-in, and opens a PR with `gh`. The PR body is Claude's
   description plus a fixed footer that says it came from one failure on `<host>` and was checked by the app's
   tests. C is set as the assignee.
7. The worktree is removed afterwards. Evidence is kept under `data/` (which is never committed) for 30 days.

### 5. What C sees

A **Fixes** page (linked from the nav, with a count of fixes waiting) lists each diagnosis: job, site, when,
status (*waiting*, *diagnosing*, *not a code bug*, *couldn't tell*, *fix ready: PR link*, *merged*, *couldn't
fix: reason*), and Claude's summary. The job page shows the same status for its own failure.

### 6. After C merges

- The Fixes page shows *merged* (the app checks the PR's state through `gh` when the page opens), and *live* once
  the PR's merge commit is in the running copy (`git merge-base --is-ancestor`).
- **Update app** (on the Fixes page, shown when `origin/main` is ahead): it refuses if the running copy has local
  changes or a run or diagnosis is in progress, then runs `git pull --ff-only` and restarts. `run.bat` / `run.sh`
  run `pip install -r requirements.txt` before starting again (Windows locks the packages a running app loaded).
- Diagnoses cut off by a restart are marked *couldn't fix: stopped when the app restarted* at startup.
- Restart: the app exits with a special code. `run.bat` and `run.sh` start it again when they see that code.
- After the restart, the jobs with a failure of the same signature as a *live* fix are offered as **Try again** (one click re-queues
  them), not re-queued silently.

## Constraints

- C runs the app on Windows from a git clone, started with `run.bat`. Claude Code is already installed for the
  Claude Code backend (`claude_code.command_prefix` handles the Windows shim).
- `trace.log` never holds typed values. The new evidence capture keeps that rule except for the page HTML, which is
  redacted and stays on the PC.
- Tests must not need Claude, git, `gh` or a network: the runner of `claude`, `git` and `gh` is injected, as
  `ClaudeCodeClient(runner=...)` already does.

## Left to the builder

- Exact table columns and the migration, page layout, and wording.
- How to build the "200+ characters copied" check efficiently.
- The exact Claude Code flags for the tool allow-list, checked against the installed `claude --help`.
- Whether the evidence trace is cut by the last `open` event or by time.
