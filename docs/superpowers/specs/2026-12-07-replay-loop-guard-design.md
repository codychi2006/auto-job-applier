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
