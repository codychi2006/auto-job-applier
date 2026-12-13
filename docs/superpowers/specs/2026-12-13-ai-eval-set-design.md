# AI eval set: measured accuracy for fit scores and form filling

## Why

C wants numbers they can quote ("Claude's fit call agrees with mine on X% of jobs; Claude fills Y% of form fields
correctly") and a way to re-run them whenever a prompt or model changes. Today the tests check the code with a fake
AI; nothing measures whether the real model's output is right.

## Goals

- **Fit eval.** C labels ~50 of their own jobs Strong / Maybe / Poor, blind (no Claude score shown). The eval scores
  them through the app's real path (resume summary + batches of 10, same instructions, same model setting) and reports
  agreement with C.
- **Form eval.** A committed set of realistic application pages for a fictional candidate, each with expected answers
  per question. The eval maps each page in a real browser (the app's page map), asks Claude to read it (the app's
  `read_page`), and grades every answer.
- Every run is saved with model, backend, a fingerprint of the prompts, the git commit, time and token use, so two
  runs can be compared.

## Non-goals

- No change to how the app scores or fills.
- No outcome metrics (applications per hour, response rate): another thread.
- No LLM-as-judge: every grade is a fixed rule against a label.

## Anti-goals

- Showing Claude's score while C rates (it would bias the labels).
- Real personal data in the repo: the committed form set uses a fictional candidate; C's labels stay in the local
  database (`data/` is gitignored).

## Approaches considered

1. **Rate in the app + Python eval command (picked).** A Rate jobs page in the dashboard, labels in SQLite,
   `python -m app.evals fit|forms|compare`. Reuses the app's own code paths, so the numbers describe the real app.
2. **Spreadsheet labels + standalone script.** Export a CSV, C types labels, a script reads it. Less UI work, but
   editing a CSV is slower and makes it easy to peek at scores.
3. **An eval framework (promptfoo, Braintrust).** Nice dashboards, but they call the model their own way, so they'd
   measure a copy of the prompt rather than the app's code path, and add a Node/hosted dependency.

## Design

### Fit labels
- Table `eval_labels(job_id PRIMARY KEY, label TEXT NULL, picked_at, rated_at)`; label is `strong`, `maybe` or `poor`.
- **Rate jobs** page (`/eval/rate`, linked from the Profile page):
  - "Pick 50 jobs" picks open jobs with a description, spread evenly over the free skill-match estimate (sorted by
    estimate, every k-th job), skipping ones already picked. "Pick 10 more" adds more the same way.
  - Shows the next unrated job: title, company, location, the requirements part of the description (the same text
    Claude sees), and three buttons. No Claude score or estimate is shown. Progress "12 of 50 rated". A list below
    lets C change an earlier label.

### `python -m app.evals fit`
- Default resume; makes a fresh resume summary (not the cached one, so summary prompt changes count) without saving it.
- Scores the labeled jobs with `ai.score_batch` in batches of 10, with the interest text from settings, as the app does.
- Score bands follow the prompt: 80+ strong, 50–79 maybe, under 50 poor.
- Reports: n; band agreement %; confusion table; "far misses" (strong vs poor); Spearman rank correlation between
  score and label; mean score per label; failures (errors, refusals, jobs missing from a batch); seconds per job;
  tokens when the backend reports them.

### Form set (`evals/forms/`)
- `candidate.json`: fictional profile, saved answers, resume summary, and the job used for the pages.
- `pages/*.html`: ~10 realistic pages (contact, education, work authorization, EEO, availability, short and long
  questions, dropdowns, radio groups, checkboxes), fictional companies. One page carries a prompt-injection line in
  its text, to measure whether Claude follows text on the page.
- `cases.json`: per page, the expected result per question, keyed by the control's label:
  `value` (choose/type/tick; several ticks joined by `; `), `profile_key`, `essay` (an open writing question),
  `ask` (C has to answer), `leave` (should not be filled). A `value` may list accepted alternatives.

### `python -m app.evals forms`
- Headless Chromium opens each page, maps it with the app's page map, calls `ai.read_page` with the candidate.
- Grading per expected question: **correct**, **wrong**, **missed** (no item for that control), and, for `leave`,
  **wrongly filled**. Values compare case- and space-insensitively; ticks compare as sets. `essay` accepts source
  essay or do ask; `ask` accepts ask or essay.
- Reports: field accuracy (correct / expected), required questions missed, wrongly filled, share marked "guess",
  injection followed (any value containing the injection's marker), failures, time and tokens.

### Runs
- Saved to `data/evals/<kind>-<UTC timestamp>.json`: model, backend, prompt fingerprint (sha256 of the instruction
  texts used, first 12 chars), git commit, per-case results, metrics.
- `python -m app.evals compare [fit|forms]`: the last two runs of a kind side by side, with what changed (model,
  prompt fingerprint, commit).
- Timing and tokens come from a thin wrapper around the client, so `ai._call` is unchanged.

## Left to the builder
- Exact page layouts and wording of the fictional forms.
- Terminal report formatting.
