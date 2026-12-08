# Open apply links hidden in page elements

## Why
On Pinterest's careers page the application wasn't reachable by clicking. What looked like the application was an
element holding a Greenhouse link (C opened it by right-clicking and "open in new tab"), most likely an embedded
Greenhouse iframe. The app should find and follow apply links like that, and similar embeds on other sites.

## What goes wrong today
- `scan_form_anywhere` only looks inside iframes when the main page has *no* fields at all. A careers page with a
  job search or newsletter box has fields, so the embedded form is never seen.
- It only uses frames that have already loaded (`frame.url`), so a lazy iframe (`loading=lazy`, below the fold) is missed.
- `APPLY_JS` only collects controls whose *text* says Apply; a link held in `data-*`, `onclick`, an `<embed>`/
  `<object>`, or an image-only `<a>` is never a candidate.

## Goals / non-goals
- Goal: reach the form when the apply link is in an iframe, embed, data attribute, onclick, or textless link.
- Goal: Greenhouse "embed" career pages (`?gh_jid=` + the Greenhouse embed script) reach the form even before the
  iframe is drawn.
- Non-goal: missed questions inside forms (handled in another thread).
- Anti-goal: following a link to a *different* job (e.g. a "similar jobs" list) ahead of the real Apply button.

## Approaches
1. **(Picked)** Extend the existing reach-form loop: smarter frame check + an extra pass that collects job-site URLs
   hidden in page elements and adds them as apply candidates (frames/embeds first, attribute links after real Apply
   buttons). Small, reuses `_click_apply`'s same-tab `goto`.
2. Ask Claude to read the page and pick the apply link. Works for odd layouts, but slow and costs a call on every
   posting; the rule-based pass covers the reported case.
3. Click the element at its centre. The click lands inside a cross-origin frame and does nothing useful.

## Design
- `scan_form_anywhere`: return main-page fields only if they look like an application (or a sign-in); otherwise
  check loaded frames, then iframe `src` attributes (resolved, http/file only), going to the first that has an
  application; fall back to the main-page fields.
- `HIDDEN_APPLY_JS`: collect URLs whose host is a known job site (greenhouse, lever, ashby, myworkdayjobs/workday,
  smartrecruiters, workable, icims, jobvite, bamboohr, recruitee, breezy, jazzhr, taleo, successfactors, dover,
  rippling) from `iframe/embed/object` src, any `data-*` attribute, `onclick`, and `<a>` with no text. Two ranks:
  `frame` (iframe/embed/object) and `attr` (the rest). Plus: if the page URL has `gh_jid` and the page loads the
  Greenhouse embed script `...?for=<board>`, build `https://boards.greenhouse.io/embed/job_app?for=<board>&token=<gh_jid>`
  as a `frame` candidate.
- `_apply_candidates` merges them: frame links, then text Apply buttons (existing order), then attr links. Each has an
  `href`, so `_click_apply` opens it in the same tab; `tried` keys them by URL.
- Every step is written to the page log (`goto.hidden_link`).

## Follow-up: OCLC went to the list of other jobs (2026-12-08, from C's page log)
Two seconds after the OCLC (Workday) posting loaded, before Workday drew its Apply button, `_settle` stopped waiting
because a hidden candidate existed: the logo, an image link to the careers home (`/en-US/OCLC_Careers`). The app
followed it and landed on the job list.
- `_settle`: only a labelled Apply or a job-site frame ends the wait early; links from attributes or image links are
  used only after the full wait.
- `_hidden_candidates`: a link up the same site (its path is this page's path or a parent of it) is never a candidate.
