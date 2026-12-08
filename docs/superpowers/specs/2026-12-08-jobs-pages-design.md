# Jobs page: pages, smarter order, more top companies

## Why

C knows Netflix, Apple, Meta, Uber, Stripe and Figma have SWE internships open, but couldn't find them
in the app. They are fetched and stored: today's Simplify list holds all of them. The Jobs page shows
only the first 500 rows, and with C's seasons (Winter 2027 to Summer 2028, no location filter) about
3,800 jobs match. Netflix's SWE intern sat at row 1,779, Meta's at 1,907, Stripe's at 2,041. With
"Big companies only" ticked, about 1,350 match and Meta and Stripe still fell past 500. Figma isn't on
the big-company list at all.

Unscored Simplify jobs carry no description, so their free pre-score ties (50 with a keyword hit, 20
without) and they fall back to insertion order, which is arbitrary.

## Goals

- No job that matches the filter is silently cut off: the page says "Showing 1–200 of 3,837" and has
  Previous / Next links.
- Before Claude scores anything, top companies and the newest postings come first.
- Figma and other well-regarded startups and trading firms count as "big companies".

## Non-goals

- New job feeds. Simplify already lists these companies; new feeds don't help while the list is cut off.
- Changing how fit or interest scores are computed.

## Approaches (C picked A)

- **A. Pages plus smarter order (picked).** Paging and a count, and a better tie-break among equal scores.
- B. Smarter order only: famous companies land on page one, but everything past 500 stays hidden.
- C. Pages only: nothing hidden, but Netflix would still sit around page 9 unless searched for.

## Design

- `db.list_jobs` gains `offset`. A matching `db.count_jobs(...)` takes the same filters and returns
  the total. Both share one SQL builder so they can't drift apart.
- Order: fit score, then pre-score (as today), then **top company first**, then **posted date newest
  first** (missing dates last), then found date, then id. `is_big(company)` is registered on every
  connection that lists jobs, not only when the big filter is on. With "Sort by interest", interest
  stays first.
- Jobs page: 200 rows per page (my call: 500 rows is slow to scan and to render). `page` query
  parameter, 1-based; out-of-range pages clamp to the last page. Previous / Next links keep every
  filter. "Select all" selects the jobs on the current page, as the label already says.
- Scoring ("Score jobs in this filter") already walks `list_jobs` order, so top companies and new
  postings get scored first too.
- Big-company list: add Figma and a set of well-known startups, AI labs and trading firms (Ramp,
  Notion, Vercel, Plaid, Brex, Rippling, Scale AI, Retool, Airtable, Canva, Discord, Duolingo,
  Robinhood, Coinbase, Affirm, Chime, Asana, HubSpot, MongoDB, Confluent, GitLab, Samsara, Verkada,
  Anduril, Waymo, Zoox, Nuro, Perplexity, Cohere, Hugging Face, xAI, Anysphere, Replit, Supabase,
  Benchling, Faire, Gusto, Grammarly, Etsy, Wayfair, Hudson River Trading, Jump Trading, IMC,
  Optiver, Susquehanna, Tower Research Capital, DRW, Five Rings, Mistral AI, Glean). Names that would
  match unrelated companies by their first word (Mercury, Cruise, Sierra, Aurora) are left out.
  C's own edited list, if saved, wins as today; an unedited list picks up the new names.

## Left to the builder

Exact markup of the pager; test layout.
