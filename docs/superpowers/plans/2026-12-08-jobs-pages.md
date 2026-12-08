# Jobs page paging, smarter order, more top companies — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stop the Jobs page silently cutting off matching jobs, and put top companies and new postings first among equal scores.

**Architecture:** `db.list_jobs` and a new `db.count_jobs` share one SQL builder; ordering adds an `is_big(company)` tie-break and `posted_at`. `main.jobs_list` pages 200 rows at a time. `bigco.DEFAULT` gains startups.

**Tech Stack:** Python, SQLite, FastAPI, Jinja2, pytest.

**Spec:** `docs/superpowers/specs/2026-12-08-jobs-pages-design.md`

## Global Constraints

- Page size 200 (`main.PAGE_SIZE = 200`); `page` query parameter is 1-based.
- Order: fit, pre-score, top company first, posted date newest first (missing last), found date, id. "Sort by interest" keeps interest first.
- Existing callers of `list_jobs` (`limit=` keyword, positional status/q/min_score) keep working.

## Review Focus

- `page=0`, `page=-1`, `page=abc`, page past the end: clamp to 1 / last page, never 500. (Task 2 test)
- Pager links keep season, role, big, q, status, sort and show flags. (Task 2 test)
- A saved last filter (plain visit with no query) still applies, and a `page`-only query must not wipe it. (Task 2 test)
- Empty result: "Showing 0 jobs", no pager, no crash. (Task 2 test)
- Jobs with no `posted_at` sort after dated ones among ties. (Task 1 test)

---

### Task 1: Ordering, offset and count in `db`

**Files:**
- Modify: `app/db.py` (`list_jobs`, new `count_jobs`, shared `_jobs_query`)
- Test: `tests/test_jobs_pages.py`

**Interfaces:**
- Produces: `list_jobs(..., limit=500, offset=0, ...)` (new `offset` kwarg); `count_jobs(status=None, q=None, min_score=None, terms=None, categories=None, show_closed=False, big_only=False, hide_applied=False) -> int`.

- [ ] Step 1: tests `test_big_company_first_among_ties` (two unscored jobs, equal pre_score, "Acme" inserted after "Netflix": Netflix listed first), `test_newer_posting_first_among_ties` (same company type, posted 2026-10-01 vs 2026-12-01: newer first; one with no date last), `test_fit_still_wins` (scored Acme 80 before unscored Netflix), `test_offset_and_count` (5 jobs: `count_jobs()==5`, `list_jobs(limit=2, offset=4)` has 1 row), `test_count_matches_filters` (big_only and terms counts equal len of unlimited `list_jobs` with same args).
- [ ] Step 2: run `pytest tests/test_jobs_pages.py -q`, expect failures.
- [ ] Step 3: implement `_jobs_query(select, ...) -> (sql, args)` building WHERE; `list_jobs` adds ORDER BY + `LIMIT ? OFFSET ?`; `count_jobs` uses `SELECT COUNT(*)`. Register `is_big` on the connection always for both (helper `_register_is_big(c)`). ORDER: `COALESCE(fit_score,-1) DESC, COALESCE(pre_score,-1) DESC, is_big(company) DESC, COALESCE(posted_at,'') DESC, found_at DESC, id DESC`.
- [ ] Step 4: run the new tests plus `tests/test_bigco.py tests/test_web.py tests/test_filtered_scoring.py`, expect PASS.
- [ ] Step 5: commit.

### Task 2: Jobs page paging

**Files:**
- Modify: `app/main.py` (`jobs_list`), `app/templates/jobs.html`
- Test: `tests/test_jobs_pages.py`

**Interfaces:**
- Consumes: `db.list_jobs(offset=)`, `db.count_jobs(...)`.
- Produces: template vars `total`, `page`, `pages`, `first`, `last`, `page_url(n)`.

- [ ] Step 1: tests with `PAGE_SIZE` monkeypatched to 2 and 5 jobs: `test_page_shows_count` ("Showing 1–2 of 5"), `test_next_page` (`?page=3` shows 1 job, "Showing 5–5 of 5"), `test_bad_page_clamps` (`page=0`, `-1`, `abc` → page 1; `page=99` → page 3), `test_pager_keeps_filters` (`?big=1&term=Summer 2027&page=1` → Next link contains `big=1`, `term=Summer+2027`, `page=2`), `test_page_only_keeps_saved_filter` (save filter big=1, then `GET /?page=2` still applies big), `test_empty_shows_zero` ("Showing 0 jobs").
- [ ] Step 2: run, expect failures.
- [ ] Step 3: implement. A query containing only `page` counts as a plain visit for the saved filter. Pager: Previous / "Page X of Y" / Next, links built with `urlencode` of current params minus `page`.
- [ ] Step 4: run `tests/test_jobs_pages.py tests/test_web.py`, expect PASS.
- [ ] Step 5: commit.

### Task 3: More top companies

**Files:**
- Modify: `app/bigco.py` (`DEFAULT`)
- Test: `tests/test_bigco.py`

- [ ] Step 1: test `test_startups_count_as_big`: with defaults, `matches` is true for "Figma", "Stripe", "Ramp", "Scale AI", "Hudson River Trading", "Jane Street Capital", "Netflix", "Meta"; false for "Mercury Systems", "Cruise Lines".
- [ ] Step 2: run, expect failure on Figma.
- [ ] Step 3: add the spec's names under a "# Startups, AI labs, trading firms" heading.
- [ ] Step 4: run `tests/test_bigco.py`, expect PASS.
- [ ] Step 5: commit.

### Task 4: Verify against real data

- [ ] Load today's Simplify list into a temp data dir (script in `/tmp`, not committed), filter Winter 2027–Summer 2028 with Big companies on, check Netflix/Meta/Uber/Apple/Stripe/Figma SWE interns are on page 1; run the full test suite.
