# Catch postings that say they're closed: short design

**Intent:** C found a job whose page still loads but no longer takes applications. Update only closes a job when its
source stops listing it or its page returns 404/410, so this job stayed open. C asked: "yes catch that case".

**Approaches considered:**
- **(chosen) Read the page text in the apply browser, and in Update's existing page reads.** The apply browser runs
  JavaScript, so it sees messages that sites like Workday draw after load. Update already reads pasted links' pages.
- **Have Update open every job's page.** Simplify keeps many closed jobs marked active, but this means hundreds of
  slow requests per run, and plain HTTP reads miss JavaScript-drawn messages anyway.
- **Ask Claude whether the page is closed.** Costs a call per page; fixed phrases cover the common wording.

**Design (approved by C: "go"):**
- `sources.base.says_closed(text) -> bool`: one shared phrase check ("no longer accepting applications", "this job is
  no longer available", "position has been filled", "posting has expired", ...).
- `sources.base.PostingClosedError(SourceError)`; `careers_page.fetch_one` raises it when the page text says closed.
- `finder.run_update`: a pasted link whose page raises `PostingClosedError` is marked closed (like 404/410).
- Apply browser: `Session.posting_closed(job_id)` reads the tab's body text. In `runner._open`, when the tab shows no
  form and `posting_closed` is true, the job is marked closed (`db.close_job`) and the slot fails with
  "This posting is no longer accepting applications, so the app marked it closed." The queue moves on.
- Find is unchanged. LinkedIn, Indeed, Handshake and Glassdoor are never fetched.
