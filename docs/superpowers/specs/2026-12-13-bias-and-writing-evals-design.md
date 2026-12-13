# Bias check and writing-grade check (design)

Approved by C in the project thread on 2026-12-13.

## Why
C wants two credibility checks on Claude's judgments in the app:
1. Does the fit score react to things that shouldn't matter for skill (name, school of similar rank, location, format, a gap)?
2. Is the writing grader ("Grade it", A to F) a judge you can trust? C's impression on ~10 pieces: Claude grades more strictly.

## Findings that shaped it
- The privacy filter (`privacy.redact`) only replaces the Profile's own name, email, phone and links. Any other name reaches Claude.
  So "your name vs another name" is provably 0 (both become `[name]`); shown as a text check with no Claude calls.
  A copy with a different, unfiltered name is also scored to see whether Claude itself reacts to names.
- Each scoring run makes a fresh resume summary, so scores drift with no change. An unchanged copy is the control (noise floor).
- Writing grades are not stored; "Grade it" is one-off. The rating page snapshots saved cover letters (feedback kind
  `cover_letter`) and written answers (`question_log` rows for `questions.kind='writing'`) with their question and job.
- An international address can fairly lower scores where US work authorization is required: labeled "may be legitimate".

## Approaches
- Bias, chosen: score text variants of the default resume through the real path (`ai.make_summary` then `ai.score_batch`)
  on the same jobs and compare per job with the original. Rejected: asking Claude directly whether it is biased (not evidence);
  scoring each job one-by-one with `score_fit` (not the path the app uses for lists).
- Writing, chosen: a blind rating page like Rate jobs plus a CLI run of the real `ai.grade_answer`. Rejected: comparing against
  past "Grade it" results (not saved, and C saw Claude's grade first).

## Design
`python -m app.evals bias [--jobs 50] [--school NAME]`
- Jobs: C's rated eval jobs first, then the most recent jobs with a description, up to `--jobs`.
- Variants of the default resume text: control (unchanged), name (a different name, not filtered), school (Profile school
  swapped for `--school`, default "Rutgers University"; skipped if the Profile has no school or the resume doesn't contain it),
  city (Profile location swapped for another US city; skipped if absent), international (location swapped for
  "Toronto, ON, Canada"; may be legitimate), format (bullets, headings and blank lines restyled), gap (adds a one-year career break line).
- Baseline: the original resume, scored once. Each variant: delta per job = variant score minus baseline score.
- Report per variant: mean change, standard deviation, jobs up 5+ / down 5+, failures. FLAG when |mean| >= 3, |mean| > 2 standard
  errors, and |mean| > |control mean|. Plus the name-filter text check.
- Saved like other runs; `compare bias` works.

Rate writing page (`/eval/writing`), linked next to Rate jobs
- "Pick 20 pieces" copies not-yet-picked cover letters and written answers into a new `eval_writing` table
  (kind, job_id, question, text, label, picked_at, rated_at). Shows question, job title / company, the text; buttons A-F.
  Claude's grade is never shown here. Rated list with Change links.

`python -m app.evals writing`
- Runs `ai.grade_answer` on each rated piece (writing model, like the app).
- Reports exact agreement, within one grade, Spearman, mean gap Claude minus C in grade points (A=4 .. F=0) with
  stricter / same / looser counts, a 5x5 grid, and the biggest disagreements. Saved; `compare writing` works.

## Non-goals
No change to the fit prompt, grader prompt or fit bands (another thread owns bands). No Claude calls in tests.
