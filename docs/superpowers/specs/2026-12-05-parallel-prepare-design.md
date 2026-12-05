# Prepare several applications at once: design

## Intent

C wants to apply to a batch of jobs without waiting on each one. In C's words: "fill out as many questions per application as possible, then have questions per form in review". Each application should be filled as far as the app can take it. C then reviews one form at a time and answers only what's left. C still submits every application by hand.

Today the quick lane opens up to 10 jobs strictly in sequence. For each job it loads the page, scans the form and asks Claude about every unfamiliar question, and only then moves to the next job. Nothing is typed into any form until C has answered one big page covering every job. The waiting is mostly the Claude calls, done one at a time.

## Goals

- One pipeline keeps n jobs (1–10) preparing or waiting for review in the background, pulling more from the quick queue as C finishes reviews (see call 2). It opens each job as a tab in the one browser. The Claude lookups for unfamiliar questions run in parallel, up to a concurrency limit.
- As soon as a form's lookups finish, the app types everything it can into that form. That covers:
  - profile fields;
  - auto answers (confirmed 3 times or more);
  - saved short answers not yet automatic, marked "confirm";
  - the previous answer to each writing question;
  - the resume upload.
- A Review page lists the batch's forms and the state of each. C opens any form whose state is "ready" and sees only that form's open items:
  - unanswered questions;
  - "confirm" answers;
  - writing answers with "is this still good?";
  - unlabelled fields.
- C can review form 1 while later forms are still loading.
- After C saves a form's review, the app types those answers into that tab, records them under the answer-memory rules, and opens the next ready form's review.
- A Profile setting, "Parallel Claude lookups" (1–5, default 3), limits how many Claude calls run at once, across the whole app (see call 5). It protects C's plan usage limits.

## Non-goals

- Several browsers or Chrome profiles. Saved logins live in one persistent profile.
- Loading pages truly simultaneously. That would need async Playwright, and page loads are not where the time goes.
- Submitting. The app never clicks Submit.
- Keeping a batch across app restarts. A batch lives in memory, as PLANS does today. A restart closes the browser's tabs anyway.

## Anti-goals (failure even if it "works")

- An answer that hasn't been confirmed 3 times ends up submitted without C seeing it. A "confirm" value is typed into the form, but it always appears in that form's review. If C skips it, the app clears the field and records a cancel, which resets the streak.
- Two forms' answers mixed up. Every action is keyed by job id and its own tab.
- A burst of Claude calls hits the plan limit mid-batch with no explanation. When a lookup fails with the stop error from the previous feature (usage limit, not signed in), the remaining lookups in the batch fall back to exact-match and rule-based answering, as `_lookup` already does. The Review page shows one line explaining why.
- The dashboard freezes while a batch prepares. Preparing runs off the request thread.

## Approaches considered

- **A. Background queue in one browser (chosen by C).** A prepare worker opens the jobs one after another on the browser thread. Lookups run in a thread pool sized by the setting. Each form is prefilled as soon as it's ready, and the Review page works through forms as they become ready.
- **B. Truly simultaneous page loads.** This needs the browser layer rewritten with async Playwright. It's costly for little gain, because page loads take seconds and the Claude calls take most of the time.
- **C. Several browsers.** Rejected because they lose saved logins.

## How it works (decided)

### Batch and job states

Each job in a batch moves through these states:

| State | Meaning |
|---|---|
| queued | waiting its turn |
| opening | page loading and form scan |
| looking up | Claude lookups for its questions |
| prefilling | known values being typed into the form |
| ready | waiting for C's review |
| filling | C's answers being typed in |
| done | filled, waiting for C to submit in the browser |

Two other states can end a job:

- **manual**: a blocked site or a redirect to one. The tab is opened for C and nothing is typed.
- **error**: carries the reason, for example "page didn't load" or "the tab was closed".

The batch holds its jobs in order, each with a state, a FillPlan and an error message. There is one active run at a time (see call 2).

### Entry points

- The quick lane's "Open next N" starts a batch of the top N, instead of today's blocking loop.
- The job page's Prepare starts a batch of one, so both paths share the pipeline. A single job goes straight to its review once ready. The manual-job page stays as it is today.

### Thread rules

- Browser work stays on the existing BrowserSession thread: open, prefill and fill.
- Lookups (`_lookup`) run in a `ThreadPoolExecutor(max_workers=setting)`. The pool lives as long as the batch.
- SQLite opens a connection per call (already the case). Concurrent writers get `timeout=30` on connect. Lookups only read. Writes happen when C saves a review.
- Batch state is read by request threads and written by the worker, so it is guarded by a lock.

### Prefill rules

These values are typed into the form during prefilling:

| Value | Typed in | In review? |
|---|---|---|
| profile field | yes | no (listed as "filled from profile") |
| auto short answer | yes | no (listed as "auto") |
| saved short answer, not auto | yes | yes, marked "confirm" |
| writing question with a previous answer | yes | yes, "is this still good?" |
| no saved answer | no | yes |
| unlabelled field (no memory) | no | yes |
| resume file | uploaded | no |

Saving a review then works as follows:

- The app records each answer with today's actions (new, confirmed, changed, cancelled, auto).
- It types in every answer that differs from what was prefilled.
- It clears the field for skipped "confirm" and writing items.
- It attaches the cover letter if C ticked that box.
- Auto answers are recorded as "auto" when the review is saved, as today.

### Review page

`/review` is the batch view. It has one row per job with its state, and a "Review" link once the job is ready. It refreshes with the existing status poll.

`/review/{job_id}` shows one form's open items. It reuses the current question widgets, including Draft with Claude for writing questions. Saving it fills that tab in the background, marks the job done, and sends C to the next ready form's review, or back to `/review` if no form is ready yet.

### Errors

- If one job fails to open, it is marked error and the rest continue.
- If the browser is closed mid-batch, it relaunches on the next action, as it does today. Jobs whose tab vanished are marked error with the message "tab was closed, prepare again".
- If a lookup fails, that one question gets no saved answer and simply appears in review.
- If a lookup hits the stop error, the batch switches to non-Claude lookups and shows the reason once.

## Calls made after the builder check (mine, for C to check)

1. **Select, radio and checkbox "confirm" answers are not typed in ahead of time.** These fields usually can't be cleared back to blank, so a value typed in early could get submitted unseen. Instead they are pre-selected on the review page and typed in only when the review is saved. Text fields and text areas are prefilled as described above.
2. **Rolling queue instead of fixed batches (C's call).** "Always be working on n applications as long as there are more than n."
   - Starting the quick lane starts a run with a size n (1–10, the existing batch setting) and the quick lane's minimum score.
   - The run keeps n applications in progress at once. A slot frees when C saves that form's review: the form is filled and waits in its tab for C to submit. The next job from the quick queue then starts preparing in that slot.
   - A job that turns out to be manual or fails to open doesn't use a slot. It goes to a "For later" list, and the next job takes its place.
     - Manual jobs keep `apply_mode = manual`.
     - Errors are stored with their reason in a new `prep_error` column, so the list survives a restart.
     - The quick queue skips jobs with a `prep_error` until C clicks "Try again" on the For later list.
   - The run ends when the queue is empty, or when C clicks "Stop". Stop prepares nothing new, but forms already ready stay reviewable.
   - Jobs in the run are left out of the quick queue, so no job is picked twice.
   - The job page's single Prepare joins the run if one is active. Otherwise it starts a run of size 1 that ends after that job.
3. **Answers carry forward within a batch.**
   - After C saves a form's review, the app re-checks every form not yet reviewed against answer memory. This uses no Claude calls.
   - Anything that is now known gets typed into those forms. This includes changes C just made. Text fields get the new value, and the rule in call 1 still holds.
   - C answers a question once per batch, not once per form. Re-checking also gives the question its saved id, so `record` doesn't create duplicate question rows.
4. **Edits made directly in a tab are respected.** When C skips a prefilled item, the app reads that one field from the tab, and clears it only if it still holds the prefilled value. Anything C typed there is left alone. "Skip (I'll answer in the form)" keeps meaning what it says.
5. **One shared limit.** "Parallel Claude lookups" is a single gate in the AI layer (`ai._call`), so lookups, Draft with Claude, scoring and cover letters together never exceed it. After a stop error, Draft shows that same plain message.

## Constraints

- Never click Submit. Never fetch LinkedIn, Indeed, Handshake or Glassdoor (`is_blocked`).
- Keep C's answer-memory rules exactly: 3 confirms make an answer automatic, and a change or cancel resets the count. Writing answers are never automatic, and every answer is recorded.
- Windows, Python 3.11, existing FastAPI, Jinja and Playwright sync stack. No new dependencies.
- Batch size stays capped at 10.

## Left to the builder

- Module layout. A new `app/batch.py` is suggested.
- Exact styling of the Review page.
- How the batch view shows progress, beyond state per row.
- Test structure. The browser is faked through the existing launcher and page fakes. Concurrency is tested with a fake lookup that blocks on events, to prove that at most N run at once.
