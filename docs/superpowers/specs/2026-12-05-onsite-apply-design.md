# Fill LinkedIn and Handshake applications: design

## Intent

C asked to make the scraper and applier work with LinkedIn, Handshake and similar sites, signed in as themselves. Asked what hurts most, C said: "time spent copying answers mainly (jobs missing may be the same so check for that also)".

So the main goal is to stop C copying saved answers into LinkedIn Easy Apply and Handshake's own apply forms by hand. The second goal is to learn whether those sites have jobs the app is missing, without crawling them.

C picked **"You drive, the app fills"**. C opens the job and clicks Easy Apply. The app fills one step at a time when C asks it to.

## Goals

- In the app's own Chrome window (the persistent profile in `data/browser`), signed in as C, a **Fill this step** button appears on LinkedIn, Handshake, Indeed and Glassdoor pages. Pressing it fills the visible form step from C's profile, answer memory and resume, like the Greenhouse filler.
- What C types into those forms goes into answer memory under the existing rules.
- An **Add this job** button on job pages on the same sites saves the job C is viewing (title, company, location, description, URL) and says whether the app already had it.
- A count on the Jobs page: "Added from LinkedIn/Handshake: N, already known: M", so C can judge whether a search reader is worth building later.

## Non-goals

- No crawling. The app never opens, scrolls or pages through LinkedIn or Handshake by itself. It reads only the page C has open, and only when C presses a button.
- No clicking Easy Apply, Next, Review or Submit on C's behalf.
- No search-results reader. That waits for the overlap counts.
- The HTTP client (`PoliteClient`) still never fetches these domains, and Find and Update still skip them.

## Anti-goals

- Anything that hides automation: fingerprint spoofing, proxies, CAPTCHA solving, fake mouse movement, overriding `navigator.webdriver`. If a site shows a CAPTCHA or a block, C handles it, and the app does nothing extra.
- Storing C's passwords. C signs in by hand. Only the browser profile keeps the session, as it does today.
- Silently changing what C typed. Fill only touches empty fields and fields the app itself filled.

## Risk, as told to C

LinkedIn's and Handshake's terms ban automated tools, even for signed-in users. This design keeps the footprint to "the user pressed a button and text got typed in", but it can't promise the account won't be flagged. C accepted this.

## Approaches considered

1. **(chosen) You drive, the app fills.** This is the lowest automation footprint and removes the copying. C still clicks through the steps.
2. **The app clicks through Easy Apply's steps and stops before Submit.** It saves clicks, but means more automated activity and breaks more often. C declined.
3. **Finding jobs by reading search results.** Deferred until the "Add this job" counts show it's worth it.

## Design

### In-page buttons

- A small fixed toolbar is injected only on matching domains (`BLOCKED_DOMAINS`, renamed to `ONSITE_DOMAINS`), using `context.add_init_script` plus `context.expose_binding`. Its buttons are "Fill this step" and "Add this job".
- `expose_binding` is used rather than a `fetch` to localhost because these sites' content-security policies would block that.
- Sync Playwright runs binding callbacks only while the browser-owning thread is inside a Playwright call. `BrowserSession._run` must keep pumping events when idle, for example `q.get(timeout=0.25)` followed by a cheap Playwright call on timeout. The callback must not block that thread on network or Claude work. It hands the work to a worker and returns. The worker queues the browser actions back through `BrowserSession.call`.
- The toolbar shows short status text: "Filled 6 fields. 2 need you (highlighted)", "Added. Already had this job (from Greenhouse)", "No form found on this page", and so on.

### Fill this step

1. Find the form root. Use the open dialog (`[role=dialog]`) if there is one, otherwise the document. Scan only inside it with the existing `SCAN_JS`, given a root element.
2. Find or create the job. Match the current page URL by `url_key`, then by the job details read from the page (as Add this job does). If neither matches, add the job automatically.
3. `plan_fill` plus answer lookups (Claude-assisted, with the existing no-AI fallback), then `prefill_values` rules:
   - Profile fields, auto answers, saved answers on text fields and previous writing answers are typed in.
   - Unconfirmed saved answers on choice fields (select, radio, checkbox) are set too, because C reviews them right there on the page. This differs from the Review page, which has its own form for them.
   - A resume file input gets the default resume.
4. Only empty fields, or fields still holding the value the app put there, are touched. LinkedIn often prefills email and phone from the account, and those are left alone.
5. Every field the app filled from memory that isn't auto, and every question it couldn't answer, gets the yellow outline the filler already uses for drafted answers.

### Learning answers (my call, for C to check)

C answers new questions directly on the LinkedIn or Handshake form, not on the dashboard Review page.

- The injected script listens, read-only, for C's own clicks on the dialog's Next, Review or Submit button. Before the step disappears, it reads the step's field values through the binding.
- For each question the app planned for that step:
  - Unchanged from a saved answer counts as `confirmed`.
  - Different counts as `changed`.
  - A new answer counts as `new`.
  - A prefilled saved answer that C cleared counts as `cancelled`.
  - Auto answers are recorded as `auto`.
- These are the same `answers.record` actions the Review page uses, so the 3-confirms rule and the reset on change both hold.
- Questions on a step C never pressed Fill on are not recorded. The app only learns from steps it planned.
- Unlabelled fields are never recorded, as today.
- Leaving a highlighted saved answer untouched and clicking Next counts as `confirmed`. This matches the Review page, where saving with a prefilled answer unchanged also confirms it. The yellow outline is what keeps it from going unnoticed.

### Add this job

- Read title, company, location and description from the open page. Use the job's JSON-LD if present. Otherwise use a small per-site extractor (LinkedIn job view, Handshake job page), with "best effort, leave blank" fallbacks.
- `make_job(source="linkedin"|"handshake"|"indeed"|"glassdoor", external_id=<job id from URL>, apply_mode="manual")`.
- Before inserting, check `find_duplicate` (fingerprint and url_key).
  - If it matches, record `onsite_seen` (site, job_id, already_known=1) and say which source had it.
  - Otherwise insert, run the pre-score, and record already_known=0.
- No profile filters are applied, since C chose this job on purpose. Scoring works as normal.
- "Already known" means the app already had the job from one of its own sources: careers pages, ATS boards, lists or a pasted link. A match against a job that was itself added from LinkedIn, Handshake, Indeed or Glassdoor doesn't count, so seeing a job on two of those sites doesn't inflate the number.
- Fill this step's auto-add also writes an `onsite_seen` row, with the same rule.
- New table `onsite_seen(id, site, external_id, job_id, already_known, seen_at)`, unique on (site, external_id), so viewing the same job twice counts once.
- The Jobs page shows the per-site counts.

### Changes to existing behaviour

- `is_blocked` keeps its meaning for HTTP fetching and for the Quick lane. Jobs on those sites are still `manual` and never opened by the runner on its own.
- `Prepare` on such a job opens the page, as today. The manual page's text says to use Fill this step in the Chrome window.
- The README's "never reads those sites" paragraph is replaced with what the app does now and the terms-of-service warning.

## Constraints

- Build on the "Fix fill stuck on Apply page" thread's filler.py changes (new tabs, Workday steps). Branch after that PR merges.
- No new dependencies. Windows, Python 3.11, sync Playwright, FastAPI and Jinja.
- Must work with the browser launched as today (real Chrome channel, persistent profile, headless=False).
- Never press any button on these sites, and never navigate on them except when C presses Prepare for one job, as today.

## Known risks

- The builder can't sign in to LinkedIn or Handshake. Tests use saved HTML fixtures shaped like their forms, so the first real check is on C's laptop.
- Handshake and LinkedIn sometimes use custom dropdowns (typeahead "combobox" inputs) rather than native selects. The first version fills native inputs, selects, radios, checkboxes and plain text comboboxes, and highlights anything it can't fill.

- To tune against the real markup, the toolbar has a third, small **Save page** button. It writes the page's HTML to `data/page-samples/` on C's laptop, and nothing is sent anywhere. C can share a sample if a site's form isn't filled well.

## Left to the builder

- Toolbar look and position.
- The per-site extractors and the dialog-detection heuristics.
- How the idle event pump is done, provided it doesn't spin the CPU.
