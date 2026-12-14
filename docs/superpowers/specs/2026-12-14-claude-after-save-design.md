# Claude fills questions revealed after Save — design

## Why
Pressing Save on Review types C's answers, and some sites then show more questions (a whole Work Experience
block, "If yes, explain"). Today the rescan after Save (`Run._revealed_after_save`) uses only the Profile and saved
answers, so anything else sends the page back to Review with "X appeared after your answers" and C types it all.
Prefill already asks Claude about controls that appear after filling (`Run._followups`, `new_only`). Do the same here.

## Goals
- After Save, new controls the rules can't answer are read by Claude (`_read_page(force=True, new_only=new)`) and its
  answers are typed in.
- Claude's answers are guesses: the page always comes back to Review when Claude filled anything, with one line per
  filled question ("Claude filled “X”, which appeared after your answers. Check it, then Save again."). Never
  auto-continue on them.
- Questions nobody could answer still produce the existing "appeared after your answers" line.
- The loop checks once more after MAX_ROUNDS rounds. If the page is still growing it sets `read_cut` and tells C,
  instead of silently moving on with a 4th wave empty.

## Non-goals
- No Claude when the run has no Claude (`_reads_page()` false): the rules-only path stays as is.
- Revealed fields that already show a value are still skipped (separate gap, reported to C, not changed here).

## Approaches
1. Call `_read_page(new_only=...)` from `_revealed_after_save` when the rules leave a revealed question unanswered
   (chosen: same read, merge and trust flags as prefill follow-ups, small change).
2. Reuse `_followups` wholesale: it measures new controls against the prefill map, not the map taken at Save, and
   doesn't report what it filled, so it would need reshaping for both callers.
3. Always ask Claude about every revealed control: wastes calls when saved answers already cover them.
