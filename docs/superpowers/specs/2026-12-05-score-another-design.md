# "Score another N": short design

**Intent:** C asked: "can i get the option to score more than 50 if i want (score another 50 option)?" A filter stops at the cap (default 50) of current scores. C wants to go past it on purpose, one batch at a time, without changing the cap.

**Approaches considered:**
- **(chosen) A second button that ignores the per-filter cap for one batch.** It needs no settings and is explicit.
- **Raising the cap on Profile.** That already works, but it's a detour and changes Find's auto-scoring too.
- **An "unlimited" toggle.** It risks plan usage, so it's rejected.

**Design:**
- `ai.score_filtered(terms, categories, client=None, ids=None, extra=False)`. With `extra=True`, the allowance is `score_cap()`, whatever n is.
  - It scores the next cap-many unscored matching jobs, best pre-score first.
  - The message reads "Scored N more jobs (M already scored in this filter)." or "Nothing left to score in this filter."
- `POST /score-more` takes the same `term`/`role` fields as `/score-all` and runs in the background.
- The job list shows a "Score another {cap}" button next to Score whenever the filter has unscored matches. Find and the normal Score keep the cap − n rule.

**Constraints:** batches of 10, and the existing frugality rules. Score stays manual, never automatic.
