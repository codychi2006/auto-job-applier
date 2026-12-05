# Auto Job Applier — Design

Date: 2026-12-04 · Owner: C · Status: approved by C (2026-12-04)

## Intent and why

C is job hunting and wants one place that (1) finds open jobs from everywhere, including companies' own career pages, (2) tells them how to change their resume for each job, drawing on everything they have done, and (3) fills in applications so that applying is a review and a click.

C prefers **fewer, tailored applications** but wants the **option to send many quickly**. Tailoring is the default path; volume is a second lane.

## Goals

- Pull jobs, for any role, from as many legitimate sources as possible into one list, deduplicated.
- Keep an **experience library**: every past job, project, class, leadership role and skill, including ones not on the current resume.
- Upload a resume (PDF, DOCX or TXT) and get **feedback per job**: what to **cut**, what to **replace** (and with what), and what to **add**, preferring items from the experience library.
- When the library has nothing good to add, **recommend things C could go do** to close the gap (a project to build, a certification, a course, a tool to learn), specific to that job.
- Score each job's fit against the resume so the best ones float to the top.
- Generate an optional cover letter per job.
- **Fill in the application form** in a real browser window with C's profile, answers and resume, then stop. C reviews and clicks Submit.
- Track every job's status (new, saved, skipped, ready, applied, interviewing, offer, rejected).
- **Quick lane**: C sets a minimum fit score; the tool queues every job above it and opens them in batches of browser tabs, each prefilled with the default resume.

## Non-goals (v1)

- Logging in to job boards or ATS accounts on C's behalf.
- Rewriting the resume file automatically. The tool gives edits; C applies them (a generated tailored resume file can come later).
- Mobile access, hosting, multiple users.
- Email follow-ups or interview scheduling ("Sender" part of the project name is a later project).

## Anti-goals (would count as failure even if it works)

- **Submitting an application without C clicking Submit.** The filler must never click submit/apply buttons.
- Scraping sites whose terms forbid it (LinkedIn, Indeed, Glassdoor, Handshake). Jobs from those come in only when C pastes a link or the description.
- Inventing experience. Feedback may only claim things that are in the resume or the experience library; anything else must be labelled as a suggestion for C to go do.
- Getting C's accounts flagged (no high-rate hammering of any site).

## Constraints

- Runs locally on C's laptop (macOS or Windows, Python 3.11+).
- Uses the Claude API (`claude-opus-5-5`) for scoring, feedback and cover letters. C supplies credentials via `ant auth login` or `ANTHROPIC_API_KEY`.
- Data stays on the laptop in a SQLite file under `data/`, which is git-ignored.
- Code lives in a new private GitHub repo, `auto-job-applier`.

## Approaches considered

| | Approach | Trade-off |
|---|---|---|
| **A (chosen)** | Python app on the laptop: FastAPI dashboard at localhost + Playwright filler that opens a visible browser | One codebase, simple setup. The filler's browser isn't C's everyday Chrome, so sites that need a login need C to log in once in that window. |
| B | Dashboard + Chrome extension filler | Fills inside C's own signed-in Chrome; about twice the build and two things to maintain. Can be added later on top of A. |
| C | Hosted web app | Usable from a phone, but can't fill forms without B's extension anyway, and costs hosting. |

C picked **A**.

## Design

### Components

1. **Job finder** (`app/sources/`): one module per source, each returning normalized jobs `{source, external_id, title, company, location, remote, url, apply_url, description, posted_at}`.
   - ATS feeds for companies C adds (by pasting their careers page URL; the ATS is auto-detected): Greenhouse, Lever, Ashby, Workable, SmartRecruiters.
   - Generic careers pages: read `JobPosting` structured data (JSON-LD) from the page; if the page links to a known ATS board, switch to that feed.
   - Broad lists: Simplify's internship and new-grad listings on GitHub (thousands of companies' own pages), Remotive, Arbeitnow, The Muse, RemoteOK.
   - Paste-in: any job link or raw description (covers LinkedIn, Indeed, Handshake).
   - Filters from C's profile: keywords (blank = any role), locations, excluded title words, remote-only. Dedup on (source, external_id) and on (company, title, location).
   - Runs when C clicks "Find jobs" in the dashboard; one request at a time per host with a short delay.
2. **Experience library and resumes**: CRUD for experiences (kind, title, org, dates, bullets, skills, "currently on resume" flag). Resume upload with text extraction; one resume is the default.
3. **AI** (`app/ai.py`), all via structured outputs so results are reliable JSON:
   - `score_fit(job, resume)` → score 0–100, one-line why, top missing requirements. After each "Find jobs" run, new jobs that pass the free keyword filter are scored automatically, **at most 50 per run** (about $1–1.50; cap editable in settings, decided by C). Remaining jobs can be scored on demand. Scores are stored and redone only when the default resume changes.
   - `resume_feedback(job | None, resume, library)` → lists of `cut` (bullet + reason), `replace` (old → new + reason), `add` (item from library + where + reason), and `grow` (things to go do: what, why it matters for this job, rough effort). Without a job it gives general feedback.
   - `cover_letter(job, resume, library, profile)` → text C can edit.
4. **Dashboard** (FastAPI + server-rendered HTML, no JS build step): Jobs list with filters and fit scores; Job page (description, fit, feedback, cover letter, "Fill application", status buttons); Profile (contact info, standard answers, search filters); Experience library; Resumes; Companies; Quick lane.
5. **Filler** (`app/filler.py`, Playwright, visible Chromium with a persistent profile in `data/browser/` so logins stick): opens the apply URL, matches fields by label/name/placeholder to profile values (name, email, phone, links, school, work authorization, etc.), uploads the chosen resume and cover letter, then leaves the window open. Never clicks a submit button. Best-effort on unknown forms; tuned for Greenhouse, Lever and Ashby first. When C confirms in the dashboard, the job is marked applied.
5b. **Answer memory** (decided by C). Before filling, the filler scans the form and sends every question it can't answer from the profile to the dashboard, so C answers them before the form is filled.
   - **Short answers** (dropdowns, yes/no, numbers, short text, demographic/EEO questions): the first time, C answers and the answer is saved. Next time a matching question appears, the saved answer is shown pre-selected for C to confirm. After **3 confirmations in a row** it fills automatically without asking. If C changes or cancels it, the count resets to 0.
   - **Writing questions** ("Why do you want to work here?", "Describe a challenge…"): ask C once, before filling. When a similar question comes up later, show the previous answer and ask whether it's good to reuse, edit or rewrite. Never automatic. Every writing question and the answers C gave are kept in a browsable record.
   - Matching a new question to a saved one: normalized text first; if no exact match, Claude checks for a question with the same meaning.
6. **Quick lane**: choose min fit score and batch size (default 5); the filler opens that many tabs at once; C submits each and marks them applied, then opens the next batch.

### Data

SQLite tables: `companies`, `jobs`, `profile` (key/value), `experiences`, `resumes`, `feedback` (JSON payloads per job). Already drafted in `app/db.py`.

## Decided by C

- All sources, all roles; paste-in for sites that can't be scraped.
- Resume feedback = cut / replace / add, using the experience library, plus suggestions of things to go do.
- Human clicks Submit (fill-then-review).
- Small web dashboard, local Python app (approach A).
- Tailored by default, quick lane available.
- Fit scoring capped at 50 jobs per "Find jobs" run, cap editable.
- Answer memory rules for short answers (3 confirmations → automatic, reset on change) and writing questions (always confirm, keep a record).
- New private repo.

## Builder's calls (C to check)

- **Pasted links from LinkedIn, Indeed, Handshake, Glassdoor:** the tool stores the link plus a description C pastes in; it does not load those pages, and "Fill application" only opens the link for C (no Easy Apply automation). Links to any other site are loaded once to read the job details. For those jobs, scoring, feedback, cover letters and tracking work normally. If their Apply button leads to a company site, C pastes that link too and the filler + answer memory work fully; for on-site apply (Easy Apply, Indeed Apply, Handshake) the tool opens the page and the dashboard shows saved answers beside it for C to copy. (Confirmed by C.)
- **Uploading a resume fills the experience library:** the AI extracts each role, project and skill into draft library entries marked "on resume"; C reviews and edits them before they're saved.
- **Repo:** new private repo `auto-job-applier` under C's GitHub account.

## Left to the builder

- Exact page layouts and styling.
- Field-matching heuristics in the filler.
- Prompt wording, provided the anti-goal on invented experience holds.
- Test strategy (unit tests with recorded fixtures for sources and AI parsing; no live network in tests).
