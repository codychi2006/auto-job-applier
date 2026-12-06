# Unknown pages: Claude reads them, the app remembers (part 2) — design

## Why
Part 1 (PR 30) stops every unrecognized page on Review so nothing is falsely finished. That is safe but pulls C
in for steps the app could take itself (an email step's oddly named "Next", a sign-in with an account the app
already made). Part 2 cuts those interruptions, and remembers each answer so the same page costs no Claude call
next time.

## Goals
- On an `"unknown"` page, Claude says what the page is and proposes one of: click a named button, sign in with
  a saved password, or ask C.
- Harmless actions run on their own; everything else pauses with Claude's one-line description of the page.
- The verdict is remembered per site and page shape and reused without Claude.

Non-goals: solving CAPTCHAs, email verification, or creating accounts from this path (account creation stays in
the existing Apply-time sign-in flow).
Anti-goals: never click Submit / Apply / Send / Finish; never type a password the app doesn't already store;
never loop on a page.

## Approaches
1. **AI verdict + remembered pattern (chosen with C).** Compact page snapshot to Claude, structured verdict,
   stored by (host, page fingerprint).
2. **Rules only** (bigger button word lists, email-step detection): free but breaks on the next new site.
3. **Claude drives the browser freely** (computer-use style): handles anything but slow, costly, and hard to
   keep from pressing Submit.

## Design
- **Trigger:** `next_page` returns `"unknown"`. Also: after a Next click, a page that changed but has no fields,
  no Next and no Submit returns `"unknown"` instead of `"stuck"`.
- **Snapshot** (`filler.page_snapshot(page) -> PageSnapshot`): host, URL path, title, up to 8 headings, up to 20
  visible button/link texts, inputs as (label, type), first ~600 characters of visible text. No input values.
- **Fingerprint:** host + first heading + sorted button texts + sorted input types, lowercased, digits removed,
  hashed. Same shape on the same site = same pattern.
- **Memory:** new table `page_patterns(host, fingerprint, kind, action, button, note, uses, created_at)`.
  Profile page lists them with a Forget button.
- **Claude** (`ai.classify_page(snapshot) -> PageVerdict`, schema in `ai_models.py`, via `ai._call`, score model):
  `kind` in sign_in | email_step | continue | verification | confirmation | error | other;
  `action` in click | sign_in | ask; `button` (exact text from the snapshot, for click); `note` (one line for C).
- **Acting** (`Run._next`, at most 3 assisted steps per page):
  - click: only if `button` is one of the snapshot's buttons and doesn't match the submit/final words; click it,
    then continue as after a Next click.
  - sign_in: only if the app has a saved password for the host (`known_passwords`); uses existing `sign_in` with
    `on_create=None`.
  - ask, or anything refused above, or Claude off/failing: pause as in part 1, with "Claude thinks this is: <note>".
- **Remember:** store the verdict once acting moved to a different page (or immediately for ask). A remembered
  pattern that then fails to move the page is deleted and the page pauses.

## Tests
- Snapshot + fingerprint stable across digits/order; differs across hosts.
- Remembered click pattern acts with no Claude call (fake AI asserts not called).
- Claude verdict "click Submit application" is refused and pauses.
- sign_in with no saved password pauses; with one, calls sign_in with on_create=None.
- Loop guard: three assisted steps on unchanged page → pause.
- AI off → part 1 message.

## Left to the builder
Exact snapshot JS, fingerprint hash, Profile-page layout of the patterns list.
