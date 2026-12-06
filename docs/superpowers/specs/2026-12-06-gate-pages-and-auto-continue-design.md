# Sign-in choice pages, consent boxes, and carrying on after C — design

## Why
On OCLC, after the app created the account, the next page offered "Sign in with Google / Facebook / email" plus a
"I confirm that I have read and understand the privacy statement" checkbox. The app treats any page with a box as a
question page (`_open` plans any non-empty fields; `next_page` returns "next" for any fields), so it saved that
checkbox as a question. C wants: AI decides first; if it's unsure or the step is risky, stop, record what C does,
and once C has handled it carry on by itself (no Continue) and repeat C's steps next time.

## Design
- `filler.is_gate(fields)`: every field is a single checkbox whose label reads like consent (agree, consent,
  privacy, terms, confirm, acknowledge, certify, policy). Such a page is not a question page.
  - `next_page`: a gate page without a final Submit button is "unknown".
  - `Run._open`: a gate page goes through the same unknown-page handling as after Next (remembered step, else
    Claude, else stop).
- Ticking boxes: a fill may name profile key `check` (Claude) / `!check` (stored) meaning "tick this box". Only
  checkboxes on the page; never a password box. The recorder sends a checkbox's ticked state; `learn_from` keeps
  ticked boxes as `!check` fills.
- Carrying on after C: when a page pauses as unexpected (not CAPTCHA), the slot shows the message (Continue still
  works) and the worker checks the tab every 2 s. When the page's fingerprint changes, it learns C's steps and
  resumes from the tab (`BrowserSession.read_tab`: questions → prepare them; Submit-only → done; anything else →
  unknown-page handling again). Gives up watching after 30 minutes. Continue cancels the watch.
- Message: "Needs you: … Do that step in the app's browser tab; the app notices and carries on by itself (or press
  Continue)."
