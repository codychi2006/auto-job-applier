# Responsible-use limits — design

## Why
Mass applying wastes recruiters' time. The app already keeps a person in the loop and scores fit, but nothing
stops "Queue best jobs" at a fit score of 0, and nothing limits how many applications go out in a day, even
though trusted jobs are submitted by the app itself. C wants guardrails that make the honest interview answer
"I limit volume" true. Approved by C in the thread on 2026-12-13.

## Goals
- Profile gets a **Responsible use** section with two settings:
  - *Lowest fit score for Queue best jobs* (`fit_floor`, default 60, 0 to 100).
  - *Most applications per day* (`daily_cap`, default 25, 0 = no limit, 0 to 500).
- Queue best jobs never goes below the floor: a lower minimum is raised to the floor, and the Jobs card says
  "(lowest allowed: N)".
- Today's count = jobs whose `applied_at` falls on today's local date, however they were marked Applied.
- Once the count reaches the cap:
  - the app no longer presses Submit itself; the job ends on its final page with a note saying today's limit
    was reached;
  - Queue best jobs refuses to start or add jobs (plain error), and a running Queue-best run stops taking new
    jobs from it.
  - Jobs C picks by hand (Queue selected, Prepare) still work, and C can still submit by hand.
- The Jobs card shows "N of CAP applications today".
- README gets a "Responsible use" section.

## Non-goals
- Per-company or per-site limits. Blocking manual Applied marks.

## Approaches
1. **Settings checked at the two automatic entry points (chosen).** Floor clamps in `queue_best`, cap checked in
   the runner's trusted-submit and in the Queue-best feeder. Small, and leaves human choices alone.
2. Cap every route, hand-picked ones included. Rejected: C is deciding each of those, and blocking them would
   push C to work around the app.
3. Hard-coded limits. Rejected: C should see and own the numbers.

## Left to the builder
New module `app/limits.py` holds the helpers; wording of notes.
