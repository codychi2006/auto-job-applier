# Season/Role Filters and Interest Score: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** C can filter jobs by season and role, scoring only touches the filtered set (up to cap − already scored), and Claude adds an interest score next to fit.

**Architecture:**
- **Classification.** A pure `app/classify.py` derives `term`, `category` and `job_type` from a job's source, title and description. That includes the Simplify "Category:" and "Terms:" lines already stored there. `db.upsert_job` stores them, and `init_db` backfills old rows.
- **Filtering.** `db.list_jobs` filters and sorts on these fields.
- **Scoring.** `ai.score_filtered` applies the cap − n rule on top of the existing `score_new_jobs`. `score_batch` asks for interest in the same request.

**Tech Stack:** Python 3.11, FastAPI + Jinja2, SQLite (existing). No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-05-season-role-interest-design.md`

## Global Constraints

- Categories, exactly: Software, AI/ML/Data, Hardware, Product, Quant, Other. Job types: Internship, Co-op, Full-time.
- Terms are normalized to "<Season> <Year>" with Season in Spring/Summer/Fall/Winter. "N/A" and blank mean no term.
- Season rule: a job matches season S if S is in its terms, OR it has no terms and its `job_type` is Internship or Co-op.
- "Already scored" means `scored_resume_id == current default resume id`. Allowance per click is `max(0, score_cap − n)`, where n is the number of already-scored jobs matching the filter.
- Interest is requested only when Profile `interest` is non-empty, in the same batch call. There are no extra Claude requests.
- Changing `interest` clears `scored_resume_id` on all jobs. `replace_resume_file` deletes that resume's cached `resume_summary`.
- No re-fetching. Never LinkedIn, Indeed, Handshake or Glassdoor. Windows users.

## Review Focus

1. **"Software Engineer Intern" with no season, under a Winter 2027 filter.** It is included. A full-time "Software Engineer" with no season is excluded.
2. **A filter that already has cap-many current scores.** Score makes no Claude call and says so plainly.
3. **Interest box empty.** No interest is asked for, the column shows "–", and nothing crashes.
4. **An existing database with Simplify rows from before this change.** After upgrading, terms and categories are backfilled from the description lines.
5. **Resume file replaced.** The next scoring makes a fresh resume summary, and those jobs count as unscored.

---

### Task 1: Classify jobs and store the fields

**Files:**
- Create: `app/classify.py`
- Modify: `app/db.py` (columns plus MIGRATIONS for `term`, `category`, `job_type`, `interest_score INTEGER`, `interest_summary`; `upsert_job` sets the classification; `init_db` backfills rows where `category IS NULL`)
- Test: `tests/test_classify.py`

**Interfaces:**
- Produces:
  - `classify.CATEGORIES: list[str]`
  - `classify.terms_for(job) -> list[str]`
  - `classify.job_type_for(job) -> str`
  - `classify.category_for(job) -> str`
  - `classify.classify(job) -> dict` with keys `term` (comma-joined str), `category` and `job_type`.
  - `job` may be a dict or sqlite Row with `source`, `title`, `description`.
  - Simplify meta is read from the description lines `Category: …` and `Terms: …`.

- [ ] **Step 1: Write failing tests**

```python
def test_simplify_terms_and_short_category():  # description "Category: AI/ML/Data\nTerms: Summer 2027, Fall 2027" → terms ["Summer 2027","Fall 2027"], category "AI/ML/Data"
def test_simplify_long_category_names():  # "Software Engineering"→Software, "Data Science, AI & Machine Learning"→AI/ML/Data, "Quantitative Finance"→Quant, "Product Management"→Product, "Hardware Engineering"→Hardware
def test_na_term_is_empty():  # "Terms: N/A" → []
def test_unknown_simplify_category_falls_back_to_title():  # "Category: Weird", title "Quant Trader Intern" → Quant
def test_terms_from_title():  # "Software Intern - Winter '27" → ["Winter 2027"]; "Autumn 2026 Co-op" → ["Fall 2026"]; "Engineer" → []
def test_job_type():  # "SWE Intern"→Internship; "Co-op Engineer"→Co-op; source simplify_intern + "Engineer"→Internship; "Engineer"→Full-time
def test_title_category_rules():  # "Machine Learning Engineer"→AI/ML/Data, "FPGA Engineer"→Hardware, "Associate Product Manager"→Product, "Backend Developer"→Software, "Recruiter"→Other
def test_upsert_stores_classification(tmp_db)
def test_backfill_existing_rows(tmp_path, monkeypatch):  # create DB via init_db, insert a Simplify row with SQL leaving the new columns NULL, call init_db again → classified
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_classify.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - Title term regex: `\b(spring|summer|fall|autumn|winter)\s*'?\s*(20)?(\d{2})\b`, case-insensitive.
  - Category title rules are checked in this order: Quant, AI/ML/Data, Hardware, Product, Software, Other. Match words on word boundaries.
  - The backfill runs one UPDATE per row inside `init_db` after the MIGRATIONS.
- [ ] **Step 4: Run** the full suite. Expected: all pass.
- [ ] **Step 5: Commit** `feat: season, role and job type on every job`.

### Task 2: Filters on the job list

**Files:**
- Modify: `app/db.py` (`list_jobs`, new `term_options`), `app/main.py` (`/` route, saves the last filter), `app/templates/jobs.html`, `app/static/style.css`
- Test: `tests/test_filters.py`

**Interfaces:**
- Consumes: the Task 1 columns.
- Produces:
  - `db.list_jobs(status=None, q=None, min_score=None, limit=500, terms=None, categories=None, sort="fit")`. With `sort="interest"`, it orders by `COALESCE(interest_score,-1) DESC` first, then the existing order.
  - `db.term_options() -> list[str]`: the distinct terms across jobs, sorted by year desc, then Winter, Fall, Summer, Spring.
  - `db.season_clause(terms) -> tuple[str, list]`: the SQL fragment and args for the season rule.
  - Setting `last_filter`: JSON `{"terms": [...], "categories": [...]}`, saved whenever `/` is loaded with filter params.
  - Query params on `/`: repeated `term=` and `role=`, plus `sort=`.

- [ ] **Step 1: Write failing tests**

```python
def test_season_filter_includes_unlabelled_internships(tmp_db)  # Winter 2027 intern, unlabelled intern, unlabelled full-time, Summer 2027 intern → filter Winter 2027 gives first two
def test_role_filter(tmp_db)
def test_sort_by_interest(tmp_db)
def test_term_options_order(tmp_db)  # ["Winter 2028","Summer 2027","Winter 2027","Fall 2026"] style order
def test_job_list_page_filters_and_saves_last(client, tmp_db)  # GET /?term=Winter+2027&role=Software shows only matches; setting last_filter saved
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_filters.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - The Season and Role checkboxes sit inside `<details>` blocks within the existing GET form.
  - The Sort select has Fit and Interest.
  - The table gets an Interest column. A small "Season · Role · Type" line goes under each title.
- [ ] **Step 4: Run** the full suite. Expected: all pass.
- [ ] **Step 5: Commit** `feat: filter jobs by season and role`.

### Task 3: Filtered scoring, interest score, staleness

**Files:**
- Modify:
  - `app/ai.py`: `score_batch` takes `interest: str`; new `score_filtered`; `score_new_jobs` gains `cap=None` and saves interest;
  - `app/ai_models.py`: `BatchItem.interest: int | None = None`, `interest_reason: str | None = None`;
  - `app/db.py`: `replace_resume_file` drops the summary; `PROFILE_FIELDS` gets no change, and `interest` is stored with the profile;
  - `app/main.py`: `/score-all` posts the filter; Profile saves `interest` and clears stale scores; `_do_find` passes the last filter;
  - `app/finder.py`: no change; the scorer gets `new_ids`, and main filters them;
  - templates `jobs.html` (Score button inside the filter form, with the remaining allowance) and `profile.html` (the "What I want to do" textarea).
- Test: `tests/test_filtered_scoring.py`

**Interfaces:**
- Consumes: `db.list_jobs(..., terms, categories)` and `db.season_clause` from Task 2.
- Produces:
  - `ai.matching_jobs(terms, categories, ids=None) -> list[Row]`: status new or saved, matching the filter, optionally limited to `ids`.
  - `ai.allowance(terms, categories) -> tuple[int, int]` returns `(remaining, n_scored)`.
  - `ai.score_filtered(terms, categories, client=None, ids=None) -> str`: a user-facing message, such as "Scored 12 jobs (38 already scored in this filter)." or "Already scored 50 jobs in this filter. Raise the cap on Profile to score more."
  - `score_new_jobs(job_ids, client=None, cap=None) -> int`: `cap` overrides the `score_cap` setting when not None.
  - `score_batch(jobs, summary, client=None, interest="") -> dict`.

- [ ] **Step 1: Write failing tests** with `FakeClient` and the `smart()` pattern from `tests/test_batch_scoring.py`. The fake returns interest when asked.

```python
def test_scores_only_filtered_jobs(tmp_db)  # 3 Winter 2027 + 3 Summer 2027 interns, filter Winter → only Winter ids in batch prompt
def test_allowance_is_cap_minus_already_scored(tmp_db)  # cap 5, 3 already scored with current resume among 10 matches → scores 2
def test_full_filter_makes_no_call(tmp_db)  # cap 2, 2 scored → message "Already scored 2", fake.calls == []
def test_old_resume_scores_do_not_count(tmp_db)  # scored_resume_id = other id → counts as unscored and gets rescored
def test_interest_saved_when_text_present(tmp_db)  # profile interest "quant research" → prompt context contains it; interest_score saved
def test_no_interest_text_no_interest(tmp_db)  # empty → instructions don't mention interest; interest_score stays NULL
def test_changing_interest_clears_scores(client, tmp_db)  # POST /profile with new interest → scored_resume_id NULL everywhere; same text again → unchanged
def test_replace_resume_drops_summary(tmp_db)  # save_feedback resume_summary; replace_resume_file → summary gone
def test_score_button_posts_filter(client, tmp_db, monkeypatch)  # POST /score-all term=Winter 2027 → ai.score_filtered called with ["Winter 2027"], []
def test_find_scores_only_new_jobs_in_last_filter(tmp_db, monkeypatch)
def test_empty_interest_renders_dash(client, tmp_db)
```

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_filtered_scoring.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - The interest text is appended to the cached context block: `"What the candidate wants to do:\n{interest}"`.
  - The instructions add: "Also give interest 0-100: how well the job matches what the candidate wants to do, with a one-sentence interest_reason."
  - `interest_summary` stores `interest_reason`.
- [ ] **Step 4: Run** the full suite. Expected: all pass.
- [ ] **Step 5: Update the README** (filters, interest, how the scoring limit works). Commit `feat: score within the filter and add an interest score`.
