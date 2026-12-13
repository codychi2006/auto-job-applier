# AI usage and outcome tracking: design

## Why
C needs real numbers for interviews: what each Claude call costs, how fast it is, how often it fails, which
prompt version produced it, and what the app achieves (applications filled and submitted, time per application,
how many prefilled answers C had to change, response and interview rate). Everything stays local in SQLite.

## Goals
- One row per Claude call, logged at the single chokepoint `ai._call`, for both backends (API key and Claude Code).
- An automatic prompt version id for every call, and the full text of every version kept.
- Cost per application: calls tagged with the job they were made for, where the app knows it.
- One row per application run: opened, finished, C's time on Review, pages that went on by themselves, outcome.
- A Stats page: last 7 days / 30 days / all time.

## Non-goals
- No external service (no Langfuse, LangSmith, OpenTelemetry backend). Local only.
- No measured quality evaluation of Claude's answers (separate thread).
- No new response-status field: the existing statuses (applied, interviewing, offer, rejected) are the outcome.

## Anti-goals
- Logging must never break or slow a Claude call: a logging failure is swallowed.
- No prompt or answer text in the call log (privacy; the prompt *template* text is stored per version, never the
  per-call user content).

## Approaches considered
1. **Log in `ai._call` (chosen).** One place, both backends, every purpose. Purpose = the output schema's class
   name (FitScore, PageRead, ...).
2. Decorate each `ai.*` function. More precise names, but 25 places to keep in sync and easy to miss new ones.
3. OpenTelemetry spans to an external collector. Industry-standard but needs a backend C must run; overkill here.

Prompt versions: **content hash (chosen)** of instructions + guidance + output schema, first 8 hex chars of
sha256, versus hand-numbered constants (forgotten on edits). The hash changes whenever the prompt or schema does.

## Design
### Tables
- `ai_calls(id, at, purpose, model, backend, prompt_version, job_id, input_tokens, output_tokens,
  cache_write_tokens, cache_read_tokens, cost_usd, latency_ms, ok, error)`
- `prompt_versions(version PK, purpose, text, first_seen)` — instructions+guidance+schema JSON.
- `app_runs(id, job_id, started_at, ready_at, finished_at, review_s, pages, auto_pages, outcome)`;
  outcome one of `submitted_by_app`, `ready_for_you` (reached the last page, C submits), `failed`, `stopped`.

### Cost
API: price table per model (input, output, cache write = 1.25x input, cache read) from Anthropic's current
pricing: Opus 5.5 $4/$20 (cache read $0.20), Sonnet 5.5 $2/$10 ($0.10), Haiku 5.5 $0.10/$0.50, Fable 5.2 $8/$40
($0.20). The model that actually served the reply (`resp.model`, which can differ after a server-side fallback)
is the one priced. Unknown model → cost NULL. Claude Code: its JSON reply's `usage` and `total_cost_usd`
(API-equivalent; C's plan isn't billed per call) are used directly; latency is `duration_ms` if given.

### Job tagging
`ai.for_job(job_id)` context manager sets a thread-local job id read by `_call`. The run's worker thread and
pool tasks wrap per-slot work in it; web handlers for one job (resume feedback, cover letter, Grade it) too.
Batch scoring isn't tagged (one call covers many jobs).

### Runs
`Run` records a run row when a slot opens, sets `ready_at` when it first waits for Review, adds Review seconds
(ready → Save) each page, and closes it when the slot finishes (submitted / done at last page / failed).

### Stats page (`/stats`, nav link)
Period tabs 7d / 30d / all. Sections:
- AI: calls, failure rate, total cost, cost per application (tagged calls / runs), median and p90 latency;
  table by purpose; table by prompt version (purpose, version, calls, avg tokens, avg cost, failures, median ms).
- Applications: runs started, reached submit, submitted by the app, failed; median minutes per application;
  median Review minutes.
- Answers on Review: share of prefilled answers C changed (question_log `changed` / (`changed`+`confirmed`)).
- Responses: applied jobs, of which interviewing/offer/rejected; interview rate = (interviewing+offer)/applied.

## Left to the builder
Exact layout of the page; percentile maths in Python over fetched rows.
