# Fast known pages — plan

Spec: `docs/superpowers/specs/2026-12-08-fast-known-pages-design.md`. TDD: each step test first.

1. `pagemap._sig`: controls only (kind, label, options, required). Test: same controls with different text
   lines → same sig; a new control → different sig.
2. `runner._read_page`: mark the page after any uncut read with nothing refused (guesses / notes allowed).
   Test: a read with a guess marks the page.
3. `runner._read_page`: known page skipped when required and writing questions are answered (optional empty
   ones allowed). Test: known page with an unanswered optional question → no Claude call; unanswered required
   → Claude reads.
4. `runner._followups`: rules first for new controls; Claude only when they leave a required / writing question
   empty and the page state isn't known; mark follow-up reads. Tests: follow-up with a saved answer → filled,
   no Claude; follow-up without one → Claude as before.
5. `answers.lookup`: stale "no match" link → no classify, match only questions saved since. Test with counting
   fakes.
6. Full suite; PR.
