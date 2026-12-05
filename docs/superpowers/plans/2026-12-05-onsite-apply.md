# Fill LinkedIn and Handshake applications: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** In the app's signed-in Chrome window, add a toolbar on LinkedIn, Handshake, Indeed and Glassdoor with three buttons:
- **Fill this step** fills the visible form step.
- **Add this job** saves the job and records whether the app already had it.
- **Save page** stores the HTML locally.

Answers C types are learned when C clicks Next, Review or Submit.

**Architecture:** A new module, `app/onsite.py`, holds the site rules, job extraction, step planning and learning, and the `onsite_seen` table helpers. It is pure or DB-only, so it's unit-testable without a browser.

`app/filler.py` gets:
- a root-scoped scan
- the toolbar init script, injected into the persistent context with `expose_binding`
- an idle event pump in `BrowserSession._run`, so bindings fire while the app is idle
- an `OnsiteAssistant` that runs the button actions on worker threads and touches the page only through `BrowserSession.call`

**Tech Stack:** Python 3.11, sync Playwright, FastAPI, Jinja, SQLite, BeautifulSoup, pytest.

**Spec:** `docs/superpowers/specs/2026-12-05-onsite-apply-design.md`

## Global Constraints

- Never click any button or link on these sites. Never navigate on them except when C presses Prepare, Open LinkedIn or Open Handshake.
- No anti-detection of any kind. No `navigator.webdriver` overrides, no fake input events. Values are set with Playwright's `fill`, `select_option` and `check`, as the filler already does.
- `PoliteClient` and `is_blocked` keep blocking these domains for HTTP fetching and for the Quick lane.
- No new dependencies. No stored passwords.
- Only touch fields that are empty, or that still hold the value the app put there.
- Answer memory uses `answers.record` with the actions `new`, `confirmed`, `changed`, `cancelled` and `auto`. Unlabelled fields are never recorded.
- "Already known" means a duplicate exists whose `source` is not an onsite site (`linkedin`, `handshake`, `indeed`, `glassdoor`).
- **Builder's call:** the resume file input is not auto-uploaded on these sites. Every upload would add another copy to C's LinkedIn or Handshake documents. It is outlined yellow instead.

## Review Focus

1. **A job page without JSON-LD and with an odd layout.** Add this job must still save it with whatever it found, or say "Couldn't read this job" and never crash. Test in Task 1.
2. **C presses Fill twice on the same step.** The second press must not overwrite what C typed, and must not double-record. Test in Task 2.
3. **C clicks Next on a step they never pressed Fill on.** Nothing is recorded. Test in Task 3 (`learn_step` with no state is a no-op).
4. **The browser window was closed while a button action ran.** The action fails quietly, and the next launch reinstalls the toolbar. Test in Task 3 (relaunch keeps the bindings).
5. **Claude unavailable during lookups.** Fall back to `runner.no_ai_lookup`, the same as the runner. Test in Task 2.

---

### Task 1: Sites, extraction, Add this job, overlap counts

**Files:**
- Create: `app/onsite.py`
- Create: `tests/fixtures/onsite/linkedin_job.html` (LinkedIn job view, no JSON-LD)
- Create: `tests/fixtures/onsite/handshake_job.html` (JSON-LD JobPosting)
- Create: `tests/fixtures/onsite/blank.html`
- Modify: `app/db.py`, adding the `onsite_seen` table to the schema
- Test: `tests/test_onsite.py`

**Interfaces:**
- Produces:
  - `SITES: dict[str, str]`, a domain-to-site map (`linkedin.com: linkedin`, and so on)
  - `site_for(url: str) -> str | None`
  - `external_id_for(site, url) -> str`: LinkedIn `/jobs/view/<id>` or `currentJobId=<id>`, Handshake `/jobs/<id>`, otherwise `url_key(url)`
  - `extract_job(url: str, html: str) -> dict | None`, a `make_job` dict with `apply_mode="manual"`, or None if there's no title
  - `AddResult(job_id: int, created: bool, already_known: bool, known_source: str | None)`
  - `add_job_from_page(url, html) -> AddResult | None`
  - `seen_counts() -> dict[str, dict]`, shaped `{site: {"added": n, "known": m}}`

- [ ] **Step 1: Write failing tests**
  - `test_site_for`: `https://www.linkedin.com/jobs/view/123` gives `linkedin`. `https://app.joinhandshake.com/jobs/9` gives `handshake`. `https://boards.greenhouse.io/x` gives None.
  - `test_extract_linkedin_without_jsonld`: the fixture gives title "Software Engineer Intern", company "Acme" and a non-empty description, with `source == "linkedin"` and `external_id == "123"`.
  - `test_extract_jsonld`: the Handshake fixture gives title, company and location from the JSON-LD.
  - `test_extract_blank_returns_none`
  - `test_add_new_then_seen_again_counts_once`: the first add gives `created=True, already_known=False`, and adding again gives `created=False`. `seen_counts()["linkedin"] == {"added": 1, "known": 0}`.
  - `test_add_known_from_greenhouse`: upsert `make_job(company="Acme", title="Software Engineer Intern", location=<same>)` from conftest. Adding the LinkedIn fixture then gives `already_known=True, known_source="greenhouse:acme", created=False`, with counts `{"added": 0, "known": 1}`.
  - `test_known_only_from_other_onsite_site_is_not_known`: add the same job from Handshake first, then from LinkedIn. The LinkedIn result has `already_known=False`.
- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_onsite.py -q` and expect failures (module missing).
- [ ] **Step 3: Implement.**
  - Add the table to the schema: `onsite_seen(id INTEGER PRIMARY KEY, site TEXT, external_id TEXT, job_id INTEGER, already_known INTEGER, seen_at TEXT, UNIQUE(site, external_id))`.
  - JSON-LD first, by reusing `careers_page._from_jsonld`. Then per-site BeautifulSoup selectors with fallbacks: LinkedIn `h1`, `.job-details-jobs-unified-top-card__company-name` / `.topcard__org-name-link`, `#job-details` / `.description__text`. Handshake `h1`, plus a link to `/employers/`. Final fallbacks are `<title>` and `og:` meta tags.
  - Duplicates are found through `db.find_duplicate`. A duplicate is "known" when its source isn't in `SITES.values()`.
- [ ] **Step 4: Run tests and expect them to pass.**
- [ ] **Step 5: Commit** with message `feat: read and save jobs from LinkedIn and Handshake pages C has open`.

### Task 2: Planning and filling one step

**Files:**
- Modify: `app/filler.py`. Make `SCAN_JS` take an optional root selector argument: `(root) => { const base = root ? document.querySelector(root) : document; ... base.querySelectorAll(...) }`. Add `scan_form(page, root=None)` and `ROOT_JS`, which returns `'[role=dialog]'` when a visible dialog contains inputs, else null.
- Modify: `app/onsite.py`
- Test: `tests/test_onsite.py`

**Interfaces:**
- Consumes: `filler.plan_fill`, `filler.Field`, `filler.FillPlan`, `answers.Lookup`, `runner.no_ai_lookup`
- Produces:
  - `StepState(job_id: int, plan: FillPlan, filled: dict[str, str])`, where `filled` maps selector to the value the app typed
  - `step_values(plan: FillPlan, current: dict[str, str], prev: StepState | None) -> dict[str, str]`: what to type now
  - `highlight_selectors(plan, values) -> list[str]`: the questions that are not auto, the unanswered ones, and the resume input
  - `safe_lookup(lookup) -> callable`, which wraps a lookup to fall back to `runner.no_ai_lookup` on any exception

- [ ] **Step 1: Write failing tests**
  - `test_step_values_skips_fields_with_user_text`: given `current={"#email": "me@x.com"}` and the profile email `"other@x.com"`, `#email` is not in the result.
  - `test_step_values_fills_choice_from_saved_answer`: a select question with `Lookup(5, "short", "Yes", auto=False)` gives `{"#sel": "Yes"}`. Saved choices are set on these sites, unlike `prefill_values`.
  - `test_second_fill_keeps_user_edit`: `prev.filled={"#q": "old"}` and `current={"#q": "edited"}` mean `#q` is not in the result. `current={"#q": "old"}` means it may be re-typed, which is a no-op.
  - `test_safe_lookup_falls_back`: a lookup that raises returns a `Lookup` without raising.
  - `test_scan_scoped_to_dialog` (Playwright, uses the `session` fixture pattern from `tests/test_apply_click.py`): on `tests/fixtures/onsite/easy_apply_step.html`, which has a search box outside `[role=dialog]` and 3 fields inside, `scan_form(page, ROOT)` returns only the 3.
- [ ] **Step 2: Run and expect failures.**
- [ ] **Step 3: Implement** `step_values`. Start from `plan.known`. For each question that isn't `no_memory` and has a `lookup.answer`, add the answer. Then drop any selector where `current` is non-empty and differs from `prev.filled`'s value for it, or where there's no prev.
- [ ] **Step 4: Run tests and expect them to pass. Run the full suite once**, since `SCAN_JS` changed.
- [ ] **Step 5: Commit** with message `feat: plan and fill one LinkedIn/Handshake form step`.

### Task 3: Learning on Next, the toolbar, bindings and the idle pump

**Files:**
- Modify: `app/onsite.py`, adding `learn_step`
- Modify: `app/filler.py`, adding `TOOLBAR_JS`, `OnsiteAssistant`, the `BrowserSession` changes and `open_site`
- Create: `tests/fixtures/onsite/easy_apply_step.html`, with a `[role=dialog]` holding First name, Phone, a select "Are you authorized to work in the US?", a textarea "Why this company?", a file input "Resume" and a "Next" button that clears the dialog
- Test: `tests/test_onsite_browser.py`

**Interfaces:**
- Produces:
  - `onsite.learn_step(state: StepState | None, values: dict[str, str]) -> int`, which returns how many answers were recorded. For each question that isn't `no_memory`:
    - auto gives `auto`
    - an empty value, where the app had filled a saved answer, gives `cancelled`
    - an empty value otherwise is skipped
    - no `question_id` gives `new`, with `kind=lookup.kind`
    - equal to `lookup.answer` (by `runner._norm`) gives `confirmed`
    - anything else gives `changed`
  - It returns 0 when `state` is None. `job_id` is passed to `answers.record`.
  - `filler.toolbar_script(hosts: list[str] | None) -> str`. The init script renders the toolbar only when `location.hostname` ends with one of the hosts, or always when `hosts is None` (tests).
  - The toolbar's buttons call `window.ajaFill()`, `window.ajaAdd()` and `window.ajaSave()`. A capture-phase click listener on buttons inside the scanned root whose text matches `/^(next|continue|review|submit( application)?)$/i` synchronously reads `window.__ajaFields` (selectors set at fill time) and calls `window.ajaNext(values)`. Radios report the checked option's label.
  - `window.__ajaStatus(text)` shows a message in the toolbar.
  - `OnsiteAssistant(lookup, profile, session_getter)` has binding handlers `fill(source)`, `add(source)`, `save(source)` and `next(source, values)`.
    - Each handler starts a daemon thread and returns at once.
    - Page work goes through `session.call(lambda ctx: ...)` using `source["page"]`.
    - Step states are kept per page in a dict keyed by `id(page)`.
  - `BrowserSession(launcher=..., assistant=None, hosts=ONSITE_HOSTS)`. On every (re)launch, if `assistant` is set: `ctx.add_init_script(toolbar_script(hosts))`, `ctx.expose_binding` for each of `ajaFill`, `ajaAdd`, `ajaSave` and `ajaNext`, and evaluate the script in the pages that are already open.
  - `BrowserSession.open_site(url)` opens a new tab at the URL and brings it to the front.
- **Idle pump:** in `_run`, use `self._q.get(timeout=0.25)`. On `queue.Empty`, when a context is open and has a page, call `ctx.pages[0].wait_for_timeout(1)` inside a try, and swallow errors.
- **Fill flow:**
  1. Scan the root with `scan_form(page, ROOT_JS)`.
  2. Get the job: an existing one by `url_key` or `find_duplicate` on `extract_job(page.url, page.content())`, otherwise `add_job_from_page`.
  3. Plan with `safe_lookup(lookup)`.
  4. Read the current values with `read_values`.
  5. Work out `step_values`, then `filler.fill(page, plan, values, resume_path=None, drafted=set(highlight_selectors(...)))`.
  6. Set `window.__ajaFields`, store the `StepState`, and set the job status to `ready` if it was `new` or `saved`.
  7. Show the status: "Filled N. M need you (yellow)." or "No form found on this page."
- **Save flow:** write `page.content()` to `data/page-samples/<site>-<YYYYmmdd-HHMMSS>.html` and show the path.
- **Wiring:** `filler.session()` constructs `BrowserSession(assistant=OnsiteAssistant(main._lookup-equivalent, db.get_profile, session))`. Use a lookup defined in `onsite` to avoid importing `main`.

- [ ] **Step 1: Write failing tests**
  - Pure `learn_step` tests in `tests/test_onsite.py`:
    - confirm increments the streak
    - change resets it
    - a new question is created
    - a cleared saved answer is cancelled
    - None state returns 0
    - a no-memory field is never recorded
  - Browser tests, with headless Chrome via `EXE` as in `test_apply_click.py`, `hosts=None`, the `tmp_db` fixture, and a stub lookup returning `Lookup(None, "short", None, False)` except `Lookup(q, "short", "Yes", False)` for the authorization question:
    - `test_toolbar_fill_fills_dialog`: open the fixture, `page.click("#aja-fill")` (the test acts as C), then wait up to 10 s. First name equals the profile's, the select is "Yes", the textarea has a yellow outline, and the file input is empty.
    - `test_next_records_answers`: after fill, the test types "Because" into the textarea and clicks Next. Wait for `question_log` to have 2 rows: `confirmed` for authorization and `new` for "Why this company?".
    - `test_fill_twice_keeps_typed_text`: the test types into First name, presses Fill again, and the value is kept.
    - `test_add_button_counts`: click `#aja-add`, and `seen_counts()` has 1 added for the fixture's host mapping. Patch `onsite.site_for` to return `"linkedin"` for file URLs.
    - `test_relaunch_reinstalls_toolbar`: close the context, call `open_site(fixture)`, and `#aja-fill` exists.
- [ ] **Step 2: Run and expect failures.**
- [ ] **Step 3: Implement** as specified above.
- [ ] **Step 4: Run the new tests, then the full suite once.** Expect all to pass.
- [ ] **Step 5: Commit** with message `feat: Fill this step / Add this job toolbar on LinkedIn and Handshake`.

### Task 4: Dashboard and README

**Files:**
- Modify: `app/main.py`
  - `POST /browser/open?site=linkedin|handshake` calls `filler.session().open_site(...)` with `https://www.linkedin.com/jobs/` or `https://app.joinhandshake.com/stu/postings`, then redirects back.
  - The jobs list passes `onsite=onsite.seen_counts()`.
- Modify: `app/templates/jobs.html`, adding the two Open buttons and the line "Added from LinkedIn: A new, K already known · Handshake: …" when any counts exist.
- Modify: `app/templates/manual.html`, adding: "In the Chrome window, click Easy Apply (or Apply), then press **Fill this step** on each step. Click Next yourself; the app learns your answers. You submit."
- Modify: `README.md`. Replace the "LinkedIn, Indeed, Handshake and Glassdoor don't allow automated tools…" block with how the toolbar works, the one-time sign-in, the Save page button, and the terms-of-service warning: their terms prohibit automated tools and can lead to account restrictions, so the app only acts when you press a button and never browses those sites by itself.
- Test: `tests/test_web.py`

- [ ] **Step 1: Write failing tests**
  - `test_jobs_page_shows_onsite_counts`: seed `onsite_seen` and expect "already known" in the page.
  - `test_open_site_calls_session`: monkeypatch `filler.session` to return a fake that records calls. POST `/browser/open?site=linkedin` gives a redirect, and the fake saw the LinkedIn jobs URL.
  - `test_open_site_rejects_unknown`: `site=evil` returns 400.
- [ ] **Step 2: Run and expect failures.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the new tests, then the full suite once.**
- [ ] **Step 5: Commit** with message `feat: open LinkedIn/Handshake from the dashboard and show overlap counts`.
