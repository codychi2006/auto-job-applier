# Big-company filter, applied jobs hidden, Find jobs folded into Update postings

C asked: "add a filter for big companies and have the filter automatically exclude applied jobs. Also replace find jobs with update postings since update postings also finds them." Clarified: applied jobs are hidden everywhere in the Jobs list by default, with an option to show them.

## Approaches (for "big")
None of the feeds (Simplify, Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Remotive, ...) carry company size.
1. **Built-in list, editable on Profile (chosen by C).** ~200 well-known large employers; free, instant, predictable.
2. Only C's own list: nothing assumed, but empty until typed.
3. Ask Claude per company: full coverage, but costs requests and can mislabel.

## Design
- `app/bigco.py`: `DEFAULT` names, `norm(name)` (lowercase, punctuation and legal suffixes like Inc/LLC/Corp dropped), `names()` (setting `big_companies`, one per line, else `DEFAULT`), `matches(company, normed)`: the company's normalized name equals a listed name or starts with it followed by a space ("Google LLC", "Amazon Web Services" match "Google", "Amazon"; "Applebee's" does not match "Apple").
- `db.list_jobs(..., big_only=False, hide_applied=False)`. Big filter runs in SQL through a registered `is_big()` function so the 500-row limit applies after filtering. `hide_applied` drops `APPLIED_STATUSES = applied, interviewing, offer, rejected`. Defaults keep every other caller unchanged.
- Jobs page: "Big companies only" checkbox (saved in `last_filter` with season and role) and "Show applied" checkbox. Applied jobs are hidden unless Show applied is ticked or the status dropdown names one of those statuses. Score and Queue-best buttons are unchanged.
- Profile page: "Big companies (one per line)" textarea prefilled with the current list; saving an empty box restores the built-in list.
- Find jobs: `run_update` already ends with `run_find(results=...)` on the same fetched results, so Update postings adds every new job Find would (same profile filters, prescore, auto-scoring of the last filter). Only gap: it takes longer since it also re-reads stored postings. Remove the Find button, `POST /find` and `_do_find`; Update postings becomes the primary button; README and empty-list text updated. `finder.run_find` stays (used by `run_update`).

## Non-goals
Company-size data from outside sources; big filter on scoring/queueing buttons.
