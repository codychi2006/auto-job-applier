# Auto Job Applier Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A local web dashboard that finds jobs from many sources, scores fit and gives per-job resume feedback with Claude, remembers C's answers to application questions, and prefills applications in a visible browser for C to submit.

**Architecture:** One Python package `app/`. SQLite (`app/db.py`) is the only state. Source modules return normalized job dicts; `app/finder.py` filters, dedups and stores them. `app/ai.py` wraps every Claude call with structured outputs. `app/answers.py` owns answer-memory rules. `app/filler.py` drives Playwright. `app/main.py` is a FastAPI app with Jinja templates.

**Tech Stack:** Python 3.11+, FastAPI, Jinja2, SQLite, httpx, BeautifulSoup, pypdf, python-docx, Playwright (Chromium), anthropic SDK 2.x, pytest.

**Spec:** `docs/superpowers/specs/2026-12-04-auto-job-applier-design.md`

## Global Constraints

- Model: `claude-opus-5-5` (overridable by env `JOBAPP_MODEL`); thinking adaptive; refusals handled via `betas=["server-side-fallback-2026-07-01"]`, `fallbacks="default"`; always check `stop_reason == "refusal"` before reading output.
- All AI outputs via `client.beta.messages.parse(..., output_format=<PydanticModel>)`.
- The filler **never clicks** a submit/apply/send button. Enforced by test.
- The tool never fetches pages on `BLOCKED_DOMAINS = ("linkedin.com", "indeed.com", "joinhandshake.com", "glassdoor.com")` (any subdomain).
- Feedback and drafted answers may only claim facts present in the resume text or the experience library; everything else goes in `grow`.
- Fit scoring: free keyword filter first, then at most `score_cap` jobs per Find-jobs run; `score_cap` default **50**, editable in settings. Re-score only when the default resume changes.
- Answer memory: short answers auto-fill after **3** consecutive confirmations; a change or cancel resets to 0. Writing answers never auto-fill; all are recorded.
- Network politeness: one request at a time per host, ≥1 s between requests to the same host, timeout 20 s, User-Agent `auto-job-applier/0.1 (personal job search tool)`.
- Tests never touch the network or the real Claude API (fixtures in `tests/fixtures/`, fake client).
- Data lives in `data/` (git-ignored); `JOBAPP_DATA_DIR` overrides it (tests use `tmp_path`).

## Review Focus

1. **A source is down or returns junk** (HTTP 500, HTML instead of JSON, missing fields): the run continues with other sources and the dashboard shows which source failed. Test in Task 4.
2. **Same job from two sources** (Simplify list and the company's Greenhouse board): it appears once. Test in Task 4.
3. **Question wording differs slightly** ("Are you legally authorized to work in the US?" vs "Are you authorized to work in the United States?"): treated as the same saved question. Test in Task 6.
4. **Scanned/image-only PDF resume yields no text:** upload is rejected with a clear message instead of storing an empty resume. Test in Task 5.
5. **Form has a button labelled "Submit application" or "Apply"**: filler fills fields and leaves it unclicked. Test in Task 8.

---

### Task 1: Storage and settings

**Files:**
- Modify: `app/db.py` (exists: jobs, companies, profile, experiences, resumes, feedback)
- Modify: `app/config.py` (read `JOBAPP_DATA_DIR` lazily via `get_db_path()` so tests can redirect)
- Create: `tests/conftest.py`, `tests/test_db.py`

**Interfaces:**
- Produces: everything already in `app/db.py`, plus
  - tables `questions(id, norm_text, text, kind['short'|'writing'], answer, confirm_streak INT, auto INT, updated_at)` and `question_log(id, question_id, job_id, answer, action['confirmed'|'changed'|'cancelled'|'new'], at)`
  - tables `sources_status(source, last_run, ok INT, message)`, `settings(key, value)`
  - `get_setting(key: str, default: str) -> str`, `set_setting(key: str, value: str) -> None`
  - `jobs` gains columns `apply_mode TEXT` (`'auto'|'manual'`), `scored_resume_id INT`, `fingerprint TEXT` (indexed)
  - `upsert_job(job: dict) -> bool` also rejects a job whose `fingerprint` already exists
- `conftest.py` fixture `tmp_db` sets `JOBAPP_DATA_DIR` to `tmp_path` and calls `init_db()`.

- [ ] **Step 1: Write failing tests** `test_upsert_dedups_by_source_id`, `test_upsert_dedups_by_fingerprint`, `test_settings_default_and_set` (`get_setting("score_cap","50") == "50"`; after `set_setting("score_cap","20")` → `"20"`), `test_default_resume_switch`.
- [ ] **Step 2:** `pytest tests/test_db.py -v` → FAIL.
- [ ] **Step 3:** Implement the schema additions and helpers.
- [ ] **Step 4:** `pytest tests/test_db.py -v` → PASS.
- [ ] **Step 5:** Commit `feat: storage for questions, settings, source status`.

### Task 2: Normalization and HTTP helper

**Files:**
- Create: `app/sources/base.py`, `tests/test_sources_base.py`

**Interfaces:**
- Produces:
  - `Job = dict` with keys `source, external_id, title, company, location, remote(bool), url, apply_url, description, posted_at`
  - `fingerprint(company: str, title: str, location: str) -> str` — lowercase, strip punctuation and words `inc|llc|corp|the`, collapse whitespace, sha1 of `company|title|location`.
  - `html_to_text(html: str) -> str` (BeautifulSoup, unescape entities first — Greenhouse content is HTML-escaped)
  - `is_blocked(url: str) -> bool` per `BLOCKED_DOMAINS`
  - `class PoliteClient` wrapping `httpx.Client`; `get_json(url) -> Any`, `get_text(url) -> str`; enforces per-host 1 s spacing; raises `SourceError` on non-2xx or bad JSON; raises `BlockedDomainError` for blocked URLs.

- [ ] **Step 1: Failing tests:** `fingerprint("Stripe, Inc.", "Software Engineer ", "NYC") == fingerprint("stripe", "software engineer", "nyc")`; `is_blocked("https://www.linkedin.com/jobs/view/1")` is True and `is_blocked("https://boards.greenhouse.io/x")` False; `html_to_text("&lt;p&gt;Hi&lt;/p&gt;") == "Hi"`; `PoliteClient` with `httpx.MockTransport` sleeps between two calls to the same host (patch `time.sleep`, assert called with ≥1.0 minus elapsed).
- [ ] **Step 2:** run → FAIL. **Step 3:** implement. **Step 4:** run → PASS. **Step 5:** commit `feat: source base helpers`.

### Task 3: ATS and list sources

**Files:**
- Create: `app/sources/ats.py`, `app/sources/lists.py`, `app/sources/careers_page.py`
- Create: `tests/fixtures/{greenhouse,lever,ashby,workable,smartrecruiters,simplify,remotive,arbeitnow,themuse,remoteok}.json`, `tests/fixtures/careers_jsonld.html`, `tests/fixtures/careers_with_gh_link.html`
- Test: `tests/test_sources.py`

**Interfaces:**
- Consumes: `PoliteClient`, `html_to_text` (Task 2)
- Produces:
  - `ats.fetch(ats: str, token: str, client: PoliteClient) -> list[Job]` for `greenhouse` (`https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true`), `lever` (`https://api.lever.co/v0/postings/{token}?mode=json`), `ashby` (`https://api.ashbyhq.com/posting-api/job-board/{token}`), `workable` (`https://apply.workable.com/api/v1/widget/accounts/{token}`), `smartrecruiters` (`https://api.smartrecruiters.com/v1/companies/{token}/postings`).
  - `ats.detect(url: str) -> tuple[str, str] | None` — recognizes `boards.greenhouse.io/<t>`, `job-boards.greenhouse.io/<t>`, `jobs.lever.co/<t>`, `jobs.ashbyhq.com/<t>`, `apply.workable.com/<t>`, `jobs.smartrecruiters.com/<t>`.
  - `lists.fetch_all(client) -> dict[str, list[Job] | Exception]` keyed `simplify_intern` (`https://raw.githubusercontent.com/SimplifyJobs/Summer2026-Internships/dev/.github/scripts/listings.json`, only `active and is_visible`), `simplify_newgrad` (New-Grad-Positions, same path), `remotive`, `arbeitnow`, `themuse`, `remoteok` (skip first metadata element).
  - `careers_page.fetch(url: str, client) -> list[Job]` — if `ats.detect` matches the URL or any `<a href>`/`<iframe src>` on the page, delegate to `ats.fetch`; else parse every `<script type="application/ld+json">` `JobPosting` (also inside `@graph` and lists).
  - `careers_page.fetch_one(url: str, client) -> Job | None` — single posting for the paste-in flow; returns `None` for blocked domains without fetching.
- Fixtures: capture one real response per source on C's machine with `scripts/capture_fixtures.py` (Task 11) if network is unavailable during build; trimmed to 2 jobs each.

- [ ] **Step 1: Failing tests:** one per source asserting the normalized fields of the first fixture job (title, company, location, url, non-empty description, `remote` flag); `test_detect` table of 6 URLs; `test_careers_jsonld_graph`; `test_careers_page_delegates_to_greenhouse`; `test_fetch_one_blocked_does_not_fetch` (MockTransport records zero requests).
- [ ] **Step 2:** run → FAIL. **Step 3:** implement. **Step 4:** run → PASS. **Step 5:** commit `feat: ATS, list, and careers-page sources`.

### Task 4: Finder

**Files:**
- Create: `app/finder.py`, `tests/test_finder.py`

**Interfaces:**
- Consumes: Task 1 db, Task 3 sources
- Produces:
  - `passes_filters(job: Job, profile: dict) -> bool` — `keywords` (any, case-insensitive in title or description; blank = all), `locations` (any substring in location; blank = all; remote jobs pass when profile location filter includes "remote" or `remote_only`), `exclude` (any substring in title → reject), `remote_only == "yes"` → only remote.
  - `run_find(client=None, scorer=None) -> FindReport` where `FindReport = {"new": int, "per_source": {name: int | str_error}}`. Collects from every company in `companies` plus `lists.fetch_all`; each source in its own try/except; writes `sources_status`; inserts via `upsert_job`; then calls `scorer(new_job_ids)` if given (Task 6 supplies `score_new_jobs`).

- [ ] **Step 1: Failing tests:** `test_filters_blank_profile_accepts_all`, `test_filters_exclude_senior`, `test_filters_remote_only`, `test_run_find_source_failure_isolated` (one fake source raises `SourceError`, another returns 2 jobs → report new==2, failing source has error string, `sources_status.ok == 0`), `test_run_find_dedups_across_sources`.
- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS. **Step 5:** commit `feat: finder with filters and per-source isolation`.

### Task 5: Resume parsing

**Files:**
- Create: `app/resume.py`, `tests/test_resume.py`, `tests/fixtures/resume.pdf`, `tests/fixtures/resume.docx` (generate in the test setup with pypdf/reportlab-free approach: build the DOCX with python-docx; commit a tiny text PDF)

**Interfaces:**
- Produces: `extract_text(path: Path) -> str` for `.pdf`, `.docx`, `.txt`; raises `ResumeError("No text found — is this a scanned PDF? Upload a text PDF or DOCX.")` when stripped text < 200 chars; raises `ResumeError` for other extensions.

- [ ] **Step 1: Failing tests:** `test_docx_text`, `test_pdf_text`, `test_empty_pdf_rejected`, `test_bad_extension`.
- [ ] **Step 2–5:** FAIL → implement → PASS → commit `feat: resume text extraction`.

### Task 6: Claude features

**Files:**
- Create: `app/ai.py`, `app/ai_models.py`, `tests/test_ai.py` (fake client returning canned `parsed_output`)

**Interfaces:**
- Consumes: db, `extract_text`
- Produces (Pydantic models in `ai_models.py`):
  - `FitScore{score:int(0..100), reason:str, missing:list[str]}`
  - `ResumeFeedback{summary:str, cut:list[Cut{bullet,reason}], replace:list[Replace{old,new,reason}], add:list[Add{experience_id:int|None, text, where, reason}], grow:list[Grow{action, why, effort:'hours'|'days'|'weeks'}]}`
  - `CoverLetter{text:str}`
  - `ExtractedLibrary{items:list[ExperienceDraft{kind,title,org,start,end,bullets:list[str],skills:list[str]}]}`
  - `QuestionMatch{match_id:int|None}`; `QuestionKind{kind:'short'|'writing'}`; `DraftAnswer{text:str, used_experience_ids:list[int]}`
- Functions (all take optional `client` for tests; all raise `AIRefused` on refusal):
  - `score_fit(job: Row, resume_text: str) -> FitScore`
  - `score_new_jobs(job_ids: list[int]) -> int` — applies `score_cap` setting (default 50), skips jobs where `scored_resume_id == default resume id`, stores `fit_score`, `fit_summary`, `scored_resume_id`; returns count scored.
  - `resume_feedback(job: Row | None, resume_text: str, library: list[Row]) -> ResumeFeedback` — system prompt states: only claim facts in resume or library; reference library items by id; anything new goes in `grow`.
  - `cover_letter(job, resume_text, library, profile) -> CoverLetter`
  - `extract_library(resume_text) -> ExtractedLibrary`
  - `match_question(text: str, candidates: list[Row]) -> int | None` — called only when no exact `norm_text` match.
  - `classify_question(text: str, field_type: str) -> str` — rule first (select/radio/checkbox/number/short text ≤ 80 chars label without "describe|why|explain|tell us" → short), Claude only for ambiguous textareas.
  - `draft_answer(question, job, resume_text, library) -> DraftAnswer`
- Model `claude-opus-5-5`, `thinking={"type":"adaptive"}`, `max_tokens=16000`, betas/fallbacks per Global Constraints.

- [ ] **Step 1: Failing tests:** `test_score_new_jobs_respects_cap` (60 jobs, cap 50 → 50 calls), `test_score_skips_already_scored_for_same_resume`, `test_refusal_raises` (fake returns `stop_reason="refusal"`), `test_feedback_prompt_includes_library_ids`, `test_classify_rules` (select → short, textarea "Why do you want to work here?" → writing without calling client).
- [ ] **Step 2–5:** FAIL → implement → PASS → commit `feat: Claude scoring, feedback, cover letters, question helpers`.

### Task 7: Answer memory

**Files:**
- Create: `app/answers.py`, `tests/test_answers.py`

**Interfaces:**
- Consumes: db `questions`/`question_log`; `ai.match_question`, `ai.classify_question`
- Produces:
  - `normalize(text: str) -> str` (lowercase, strip punctuation/asterisks/"(required)", collapse spaces, `united states`→`us`)
  - `lookup(text: str, field_type: str) -> Lookup` where `Lookup{question_id:int|None, kind, answer:str|None, auto:bool}`
  - `record(question_text, field_type, answer, action: 'confirmed'|'changed'|'cancelled'|'new', job_id) -> None`:
    - `new` → insert with streak 0
    - short + `confirmed` (answer unchanged) → streak+1; streak ≥ 3 → `auto=1`
    - `changed` → store new answer, streak 0, auto 0
    - `cancelled` → streak 0, auto 0, answer kept
    - writing → never sets auto; every action appends to `question_log`
  - `writing_history() -> list[dict]` (question, every answer given, dates) for the dashboard record.

- [ ] **Step 1: Failing tests:** `test_three_confirms_make_auto`, `test_change_resets`, `test_cancel_resets_but_keeps_answer`, `test_writing_never_auto` (5 confirms → auto False), `test_lookup_fuzzy_uses_ai_match` (fake `match_question` returns existing id), `test_normalize_us_variants`.
- [ ] **Step 2–5:** FAIL → implement → PASS → commit `feat: answer memory with confirmation streaks`.

### Task 8: Filler

**Files:**
- Create: `app/filler.py`, `tests/test_filler.py`, `tests/fixtures/forms/{greenhouse,lever,ashby,generic}.html`

**Interfaces:**
- Consumes: profile, `answers.lookup`, resume path, cover-letter text
- Produces:
  - `scan_form(page) -> list[Field]` with `Field{selector, label, field_type, required, options:list[str]}`; label from `<label for>`, `aria-label`, wrapping label, placeholder, name.
  - `PROFILE_MAP: dict[str, list[str]]` profile key → label regexes (first name, last name, full name, email, phone, linkedin, github, website/portfolio, location/city, school/university, degree, major/discipline, graduation, gpa).
  - `plan_fill(fields, profile) -> FillPlan{known:{selector:value}, questions:list[Field + Lookup]}` — pure, no browser.
  - `fill(page, plan: FillPlan, answers: dict[selector,str], resume_path, cover_letter_path|None) -> None` — fills, uploads to the first `input[type=file]` whose label matches resume/CV (cover letter to one matching cover), highlights drafted writing answers with a yellow outline. Never calls `.click()` on any element matching `SUBMIT_PATTERN = r"submit|apply|send|finish|complete"` (buttons, `input[type=submit]`).
  - `open_session() -> BrowserSession` — persistent Chromium context in `data/browser/`, `headless=False`; `prepare(job) -> FillPlan` (opens `apply_url or url`, scans); `apply(job, answers)`; for `is_blocked(url)` jobs: just opens the page, returns empty plan with `manual=True`.
- Tests use Playwright headless against the fixture HTML files (`file://`).

- [ ] **Step 1: Failing tests:** `test_scan_greenhouse_fields`, `test_plan_fill_maps_profile` (first/last/email/phone known; "Why us?" in questions), `test_fill_never_clicks_submit` (fixture form whose submit sets `window.submitted=true` → still false after `fill`), `test_upload_resume`, `test_blocked_job_is_manual`.
- [ ] **Step 2–5:** FAIL → implement → PASS → commit `feat: assisted form filler`.

### Task 9: Dashboard

**Files:**
- Create: `app/main.py`, `app/templates/{base,jobs,job,profile,library,resumes,companies,questions,quick}.html`, `app/static/style.css`, `tests/test_web.py`

**Interfaces:**
- Consumes: all previous tasks. Long work (find, score, feedback, filler) runs in a background thread; pages poll `/status` (plain fetch every 2 s, tiny inline JS).
- Routes:
  - `GET /` jobs list (filter by status, search, min score; status counts; last source results) · `POST /find`
  - `GET /jobs/{id}` · `POST /jobs/{id}/status` · `POST /jobs/{id}/score` · `POST /jobs/{id}/feedback` · `POST /jobs/{id}/cover-letter`
  - `POST /jobs/{id}/prepare` → scans form, shows "Questions before filling" page: auto answers listed read-only; saved short answers pre-filled with Confirm/Change; writing questions show previous answer (if any) with Use/Edit, or empty box with "Draft with Claude" button. `POST /jobs/{id}/fill` records each answer via `answers.record` and fills. Manual (blocked) jobs: opens page and shows saved answers to copy.
  - `POST /jobs/{id}/applied`
  - `GET/POST /profile` (includes `score_cap` setting) · `GET/POST /library`, `POST /library/{id}/delete` · `GET /resumes`, `POST /resumes` (upload → extract → `extract_library` drafts shown for review → `POST /library/import`) · `POST /resumes/{id}/default`, `POST /resumes/feedback` (general)
  - `GET/POST /companies` (paste careers URL → detect ATS → name) · `POST /companies/{id}/delete`
  - `POST /paste` (link and/or description; blocked domains require description)
  - `GET /questions` (all saved short answers with streak/auto toggles; full writing record)
- [ ] **Step 1: Failing tests** with `fastapi.testclient`: `test_home_renders_empty`, `test_paste_blocked_requires_description` (400 without description), `test_profile_saves_score_cap`, `test_questions_page_lists_writing_history`.
- [ ] **Step 2–5:** FAIL → implement → PASS → commit `feat: dashboard`.

### Task 10: Quick lane

**Files:**
- Modify: `app/main.py`, `app/templates/quick.html`, `app/filler.py`
- Test: `tests/test_quick.py`

**Interfaces:**
- Produces: `quick_queue(min_score: int) -> list[Row]` (status in `new|saved`, `fit_score >= min_score`, not blocked, ordered by score); `GET /quick`, `POST /quick/next?batch=5` opens the next `batch` jobs as tabs, each `prepare`d; questions for the whole batch shown on one page (same rules as Task 9), then filled with the default resume; jobs move to `ready`; C marks each applied.
- [ ] **Step 1:** `test_quick_queue_filters_and_orders`, `test_quick_excludes_blocked`. **Steps 2–5:** FAIL → implement → PASS → commit `feat: quick lane`.

### Task 11: Packaging and docs

**Files:**
- Create: `README.md`, `run.sh`, `run.bat`, `scripts/capture_fixtures.py`, `.env.example`
- [ ] **Step 1:** README: install (`python -m venv .venv`, `pip install -r requirements.txt`, `playwright install chromium`), auth (`ant auth login   # or set ANTHROPIC_API_KEY`), start (`./run.sh` → `uvicorn app.main:app --port 8000` and opens browser), first-run checklist (profile → resume → review library → add companies → Find jobs), what the tool will not do (submit, scrape blocked sites).
- [ ] **Step 2:** `pytest -q` → all pass.
- [ ] **Step 3:** Commit `docs: setup and usage`.
