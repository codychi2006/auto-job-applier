# Filter and score by season and role, plus an interest score: design

## Intent

C's job list mixes every season and role. A lookup found 261 Winter 2027 postings and 282 tagged Winter 2026 in the Simplify list alone, spread across software, AI/data, hardware, product and quant. Scoring caps at 50 jobs per click across everything, so the cap gets spent on jobs C doesn't want.

C's requests, in their own words:
- "add a filter for season and role, and when scoring can we score based on the filter (if already scored do not score again, score 50-n where n is the amount already scored)"
- "also add another scoring metric: interest (what the applicant wants to do)"
- "the already scored thing only works if the user has not updated his resume since the last time he scored"
- "for internships and jobs that should have a season, please include them"

## Goals

1. **Season and role are stored on each job:**
   - `term`: comma-separated seasons such as "Winter 2027" or "Summer 2027", or empty;
   - `category`: one of Software, AI/ML/Data, Hardware, Product, Quant, Other;
   - `job_type`: Internship, Co-op or Full-time.
2. **Job list filters for Season and Role.** The filter state is kept in the URL and saved as the last-used filter.
3. **Season filter rule:** a job matches season S when its terms include S. Internships and co-ops that list **no** season also match, because they could be for S. Full-time and new-grad jobs with no season don't match a season filter.
4. **Scoring respects the filter.** "Score" scores only jobs matching the current filter, with status new or saved.
   - A job counts as **already scored** when its `scored_resume_id` equals the current default resume.
   - Let n be the number of already-scored jobs that match the filter. A click scores up to `max(0, cap − n)`, best pre-score first. The cap is the existing score cap setting, default 50.
5. **Find respects the filter too.** "Find jobs" auto-scores new jobs only if they match the last-used filter, under the same cap − n rule.
6. **Interest score.** Profile gets a "What I want to do" text box. In the same batch request that gives the fit score, Claude also returns `interest` (0–100) and a one-line reason, judged against that text. This adds no extra requests.
   - The job list shows Fit and Interest columns and can sort by either.
   - If the box is empty, interest is not requested and the column shows "–".
7. **"Already scored" only means scored with the current resume and interest text.** Scores go stale, and jobs count again toward cap − n, when any of these happens:
   - **Resume file replaced:** this already clears `scored_resume_id`. The cached resume summary must also be regenerated, which it isn't today.
   - **Default resume switched:** this already works through the `scored_resume_id` comparison.
   - **"What I want to do" changed:** saving a different text clears `scored_resume_id` on all jobs.

## Non-goals

- Using Claude to classify season or role. That costs plan usage, and Simplify tags plus title rules are good enough.
- Fetching anything again. Existing jobs are backfilled from their stored description and title.

## Anti-goals

- Spending the cap on jobs outside the filter.
- Re-scoring jobs that already have a current score.
- A Winter 2027 filter that hides internships just because their posting doesn't name a season.

## Approaches considered

- **A. Store fields, derived for free (chosen).** Simplify's `terms` and `category` go into columns at fetch time. Every other job gets its season, role and type from title rules. Existing rows are backfilled from the "Terms:" and "Category:" lines already in the description, plus the title.
- **B. Ask Claude to tag each job.** This would be more accurate on vague titles, but it costs plan usage on hundreds of jobs. Rejected.
- **C. Filter by searching the description text only.** No schema change, but it can't express the internship rule and is slow and fragile. Rejected.

## How it works (decided)

### Deriving the fields (`app/classify.py`, pure functions)

**`terms_for(job)`:**
- For Simplify jobs, use the listing's terms, normalized to "<Season> <Year>". Drop "N/A": 3,426 of 17,876 live listings use it.
- Otherwise, take matches of `(spring|summer|fall|autumn|winter)\s*'?(20)?\d{2}` from the title. "autumn" becomes "Fall", and a two-digit year becomes 20xx.
- Return an empty list if nothing matches.

**`job_type_for(job)`:**
- "Co-op" if the title has co-op, coop or "co op".
- "Internship" if the title has intern or internship, or the source is `simplify_intern`.
- Otherwise "Full-time".

**`category_for(job)`:**
- Map Simplify categories. The live feed was checked on 2026-12-05: of 17,876 listings, almost all use the short names (AI/ML/Data 7,098, Software 5,661, Hardware 3,394, Product 974, Quant 661). A few still use the long names (Software Engineering 61, Data Science, AI & Machine Learning 25, and one each for the rest). Both forms are accepted, and an unrecognized label falls back to the title rules below:
  - Software or Software Engineering → Software;
  - AI/ML/Data or Data Science, AI & Machine Learning → AI/ML/Data;
  - Hardware or Hardware Engineering → Hardware;
  - Product or Product Management → Product;
  - Quant or Quantitative Finance → Quant;
  - anything else → the title rules.
- Otherwise use ordered title keyword rules:
  - quant, trading or trader → Quant;
  - machine learning, ML, AI, data or research scientist → AI/ML/Data;
  - hardware, embedded, FPGA, ASIC, electrical or firmware → Hardware;
  - product manager or PM → Product;
  - software, developer, engineer, SWE, backend, frontend, full stack, mobile or devops → Software;
  - else → Other.

Fields are set on insert (`finder` / `upsert_job`). A one-time backfill runs in `init_db` for rows where `category` is NULL.

### Filtering

`db.list_jobs` gains `terms: list[str] | None`, `categories: list[str] | None` and `sort: "fit" | "interest"`.

The season rule in SQL: `(term LIKE '%S%' OR (COALESCE(term,'')='' AND job_type IN ('Internship','Co-op')))`, ORed across the selected seasons.

The Season options are the distinct terms present in the database, newest year first. The Role options are the fixed six categories.

### Scoring

- `ai.score_new_jobs(job_ids, client=None, cap=None)` stays the engine.
- A new `ai.score_filtered(terms, categories, client=None) -> int` does the following:
  1. computes the matching jobs (status new or saved);
  2. computes n, the matching jobs with `scored_resume_id == current resume`;
  3. calls `score_new_jobs` with the unscored matches and `cap = max(0, cap − n)`.
- If the remaining allowance is 0, it returns a message like "Already scored 50 jobs in this filter. Raise the cap on Profile to score more."
- `BatchItem` gains `interest: int | None` and `interest_reason: str | None`. These are requested only when the interest text is non-empty, with instructions to judge the posting against "What the candidate wants to do: …". The text goes in the cached context block, next to the resume summary.
- New columns: `jobs.interest_score INTEGER` and `jobs.interest_summary TEXT`.

### Staleness

- `replace_resume_file` also deletes that resume's cached `resume_summary` feedback row.
- When the Profile save changes `interest` (stored with the profile fields), it runs `UPDATE jobs SET scored_resume_id=NULL`.

### UI

- **Job list:**
  - Season multi-select (checkboxes in a `<details>`), a Role multi-select, and Sort (Fit, Interest).
  - The Score button posts the current filter, labelled "Score jobs in this filter (up to N more)".
  - The table gets an Interest column. A Season and Role line appears under each title.
- **Profile:** a "What I want to do" textarea, with help text along the lines of "Roles, domains, kinds of problems, things you want to avoid. Used for the interest score."

## Constraints

- No new dependencies. Windows. Existing fetch rules: never LinkedIn, Indeed, Handshake or Glassdoor.
- Migration is required for an existing database: add columns, then backfill.
- Scoring stays frugal: batches of 10, trimmed excerpts, and no extra requests for interest.

## Known limitation

When Find skips a Simplify posting because the same job already came from a company's careers page, the Simplify tags are lost. The title rules and the internship rule still classify that job.

## Left to the builder

- Exact keyword lists beyond those above. Keep them in one place and test them.
- Styling of the filter controls.
