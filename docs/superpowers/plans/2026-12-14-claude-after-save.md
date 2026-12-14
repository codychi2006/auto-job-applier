# Claude fills questions revealed after Save — plan

Spec: `docs/superpowers/specs/2026-12-14-claude-after-save-design.md`

1. Tests in `tests/test_followups_after_save.py` (fail first):
   - A revealed question with no saved answer, Claude on: Claude is asked with the control marked "(new)", its
     answer is typed with `fill_more`, the page comes back to Review (no Next) with a "Claude filled" line, and
     `_can_continue` is false.
   - Saved answer covers the revealed question: no Claude call, page moves on (existing test, Claude still forbidden).
   - Claude off: unchanged "appeared after your answers" line (existing test).
   - Questions keep appearing for more than MAX_ROUNDS rounds: `read_cut` set, page back on Review, a line saying so.
2. `Run._revealed_after_save`: loop `MAX_ROUNDS + 1` times; on the extra round, any new control sets `read_cut` and
   adds a line. Per round, plan with the rules; when some revealed question is left unanswered and
   `_reads_page()`, call `_read_page(slot, force=True, new_only=new)`, type its new values, and report each filled
   question and each still-empty one.
3. Run the whole suite; open a PR.
