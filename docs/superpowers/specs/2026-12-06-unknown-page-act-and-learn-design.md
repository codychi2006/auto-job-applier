# Unknown pages: act on them, and learn from what C does — design

## Why
After PR 31, C saw the app describe unknown pages ("Claude thinks this is: …") instead of handling them. Root
causes (from the code): the only actions were "press one button" and "sign in with a saved password"; the prompt
told Claude to hand over anything with an email box, account creation, verification or errors; and an "ask"
verdict was remembered, so that page always stopped afterwards. C wants the app to take the step itself, and to
remember what C did when it does have to stop.

## Goals
- On an unknown page the app can type Profile details into boxes, press a button, sign in with a saved password,
  or create an account (same flow and password saving as at Apply time).
- It stops only for: verification codes, CAPTCHAs, site errors, a box it has no Profile value for, or an answer it
  can't check (button not on the page, Submit-like button).
- "Ask" verdicts are not remembered.
- While paused on an unexpected page, the app records C's clicks and typing in that tab. On Continue it saves
  "type these Profile details, press this button" (or "sign in" when the page had a password box) for that site
  and page layout, and repeats it next time without Claude.

Anti-goals: never press Submit/Apply/Send/Finish/Complete; never store or replay what C typed into a password box;
never send typed values to Claude (only labels; Claude names Profile *keys*, the app looks up the values).

## Approaches
1. **Profile-key fills + recorder (chosen).** Claude (or the recording) maps input labels to Profile keys; the app
   fills from the Profile. Values never leave the machine and stay current if the Profile changes.
2. Store literal typed values: simpler but stale and leaks what C typed into memory.
3. Let Claude drive freely: rejected in part 2 (cost, Submit risk).

## Design
- `PageVerdict`: `action` in click | sign_in | create_account | ask; new `fills: list[PageFill]`,
  `PageFill(input: str, profile_key: str)`. Prompt lists Profile keys (not values) and says: fill boxes from these,
  then click; sign in / create account when it's an account page; ask only for codes, CAPTCHAs, errors or a box
  with no matching key.
- Safety check (`runner._assist`): every fill's input is in the snapshot, isn't a password box, and its Profile
  value is non-empty; click button is on the page and not final; sign_in needs a saved password; create_account
  needs an account email and no account already made for the host (else sign_in).
- `filler.act_on_page(job_id, action, button, fills, on_create)` with fills as [(label, value)].
- `page_patterns` gains `fills` (JSON of [label, profile_key]); "ask" isn't saved; `source` column ("claude" or
  "you").
- Recorder: on an unexpected-page pause the runner calls `session.watch_page(job_id)` (exposed function + init
  script capturing clicks on buttons/links and `change` events with the input's label and type) and keeps the
  paused snapshot. On Continue, `Run._open` calls `session.recorded(job_id)`, maps typed values to Profile keys by
  exact match (passwords dropped), takes the first non-final click whose text was on the paused page, and saves the
  pattern (action sign_in if the page had a password box). Nothing is saved without such a click.
- Profile page: "What the app does" shows fills ("types your email, clicks Next") and who taught it.

## Tests
Unit (fakes): fills validated against snapshot/profile; password box fill refused; create_account path; ask not
saved; recorded events → pattern; password typing never saved; final click ignored. Browser: act fills then clicks;
recorder captures a click and a typed email on a fixture page.
