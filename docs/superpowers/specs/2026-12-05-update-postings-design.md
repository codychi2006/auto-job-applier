# Update job postings: short design

**Intent:** C asked: "is there a way to update job postings? if not, add a button to do so". Find only adds new jobs. Existing rows never change, and closed postings stay listed as open.

**Approaches considered:**
- **(chosen) A separate "Update postings" button** that refetches every source and reconciles it with stored jobs.
- **Fold this into Find.** It could surprise C by hiding jobs on every Find. C asked for a button.
- **Visit every job's page one by one.** That's slow and impolite to sites. List feeds already say what's open.

**Design (approved by C: "sounds good"):**
- `finder.run_update(client=None, scorer=None, list_fetcher=..., company_fetcher=..., page_fetcher=careers_page.fetch_one) -> dict` works like `run_find`, plus the following.
  - **Updating stored jobs:** every fetched job, before profile filters, that already exists by `(source, external_id)` has its title, location, description, url, apply_url, posted_at, term, category and job_type updated. If the description changed and the job had a score, `scored_resume_id` is cleared. A closed job that is seen again is reopened (`closed_at` = NULL).
  - **Marking closed jobs:**
    - Each source group (a company or a list) that loaded without error and returned at least 1 job "covers" the job sources it returned.
    - A stored job whose source is covered, but whose external_id wasn't returned, gets `closed_at = now`.
    - A group that fails, or returns 0 jobs, closes nothing.
  - **Jobs no group covers** (pasted links, or companies since removed) get their page read with `page_fetcher(url)`, at most 100 per run.
    - Blocked sites are never fetched.
    - HTTP 404 or 410 marks the job closed.
    - A found job updates the fields.
    - Any other error leaves the job alone.
  - **New jobs** are added as in Find: profile filters, pre-score, then the filtered scorer.
- New column `jobs.closed_at TEXT` (with migration).
- **Where closed jobs are hidden:**
  - `list_jobs` hides closed jobs unless `show_closed=True`. Jobs with status applied, interviewing or offer always show, with a "posting closed" note.
  - Scoring (`matching_jobs`, `count_filtered`) and the quick queue skip closed jobs.
- **UI:**
  - An "Update postings" button next to Find (background task "update"). Its message reads "Updated N, closed M, reopened K, new J."
  - A "Show closed" checkbox in the filter form.
  - A "Closed" badge in the list and on the job page.

**Constraints:** never fetch LinkedIn, Indeed, Handshake or Glassdoor. Use the polite client with its per-host delay. Don't change Find's behaviour.
