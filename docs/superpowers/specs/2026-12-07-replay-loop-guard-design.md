# Saved steps replay and never loop (design)

## Why
C told Claude what to do on OCLC's sign-in choice page ("tick the privacy box, sign in with email") and it worked.
The next time the app reached that page, the saved steps didn't get it through, and the app kept re-running them
on the page every few seconds.

## Root cause
Both in `Run._assist`, the path a gate / unrecognized page takes:
1. **Replay stopped after the steps.** It returned `acted = outcome != "unknown"`. The told steps on a sign-in
   choice page land on another page the app doesn't recognize (the email sign-in page), so `acted` was False and
   `_resolve` stopped and paused. Right after `tell`, the same situation carries on (`tell` calls `_resolve` on what
   the steps brought), which is why live instructions worked and the saved copy didn't.
2. **No loop guard.** After the pause, the watch sees the tab change and carries on through `_assist`. When the
   site came back to the same choice page, the saved steps ran again, paused again, and so on.

## Fix
- After the saved steps run, check the tab. If the outcome is known, or the page changed, the replay counts as
  acted, so `_resolve` gives the next page its own look (saved rule, Claude, else C).
- A told rule runs at most once per job and page (`("assist", fingerprint)` in `Slot.replayed`; `tell` marks it
  too). If the page comes back, or the steps didn't change the page, the app falls back to Claude's look at the
  page, then pauses for C. Claude's answer is used but never saved over the rule C told Claude.
- A rule whose steps fail to run (button gone) is still forgotten, as before.

## Follow-up: the same bug while "prefilling"
C saw it again after the fix above, with the job stuck on "prefilling". That is the other replay path: when the
sign-in choice page has any box besides the consent box, it isn't a gate, so it is prepared as a question page and
`Run._replay` runs the saved steps first. `_replay` only used the result when it was "next" (questions); when the
steps opened the sign-in page ("unknown"), it went on to prepare and type into the old page's boxes on the new
page.

Fix: when the saved steps take the tab off the page, `_plan` carries on from where they went
(`_after(_resolve(outcome))`, as right after telling Claude). When the steps change nothing, the page is prepared as
it is. Either way the steps run once per job and page, so a page that comes back isn't replayed again.

## Follow-up 2: what C's page log showed (2026-12-08)
The page log from a real OCLC run (Workday) showed the actual loop; neither earlier guess was it:
- OCLC's sign-in choice page (`/apply/autofillWithResume`: "Sign in with Apple / Google / email", a "Choose one"
  list and a privacy confirm drawn as a button) is read as a question page, prepared, and auto-continued. Next finds
  no Next button, so the page goes to `_assist`.
- The rule remembered for that page was **"sign in"**, not C's told steps. Signing in does nothing on a page without
  a password box (`filler.sign_in` stops at once), yet `act_on_page` reported "next" because the page still had
  boxes. `_after` then counted the same page as page 2, 3, 4 ... and prepared it again each time.

Fix:
- "sign in" is only safe on a page that shows a password box (remembered or Claude's). Otherwise the rule is
  forgotten and the app stops for C.
- Any remembered or Claude step that "worked" but left the tab on the same page counts as stuck (rule forgotten).
- Claude is told that "sign in" needs a password box, and to click the email option on a page of sign-in choices.

## Follow-up 3: the sign-in form after "Sign in with email" (2026-12-08)
C's second page log: with #53, Claude clicked "Sign in with email" on the choice page, and the click brought up the
email / password form, reported as "next" with its boxes. `_after` treats a "next" page with a password box as a
failed sign-in and stopped ("Couldn't get past this site's sign-in"); Continue then signed in fine.

Fix: in `_resolve`, a "next" page that is a sign-in form is handled like an unrecognized page, so the next assisted
step signs in (saved password, a password box is on the page). A sign-in that itself fails still reports "stuck".
