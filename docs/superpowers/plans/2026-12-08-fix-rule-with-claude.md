# Fix a learned rule with Claude — plan

Spec: `docs/superpowers/specs/2026-12-08-fix-rule-with-claude-design.md`. Test-first for each task.

1. **Columns** — `db.MIGRATIONS`: `fixed TEXT DEFAULT ''` on the six rule tables; `options TEXT DEFAULT '[]'` on
   choice_matches. `rules.remembering` saves the choice list. Test: a new match stores its options.
2. **Models** — `ai_models`: `PageStepsFix`, `QuestionRuleFix`, `ReadingFix`, `QuestionMatchFix`, `ChoiceFix`;
   reuse `FieldFix`. `ai.fix_rule(model, rule_text, note)` via `_call`. Test with FakeClient: note and rule text
   reach Claude; output model returned.
3. **rulefix.py** — per kind: load (None → "That rule is gone"), describe, check, save with `fixed`. Tests per
   kind with a stub fixer: saved in place; unsafe answers refused (Submit click, password, unknown profile key,
   choice outside a known list, question id not offered, fix "none"); key changes (question rule wording) drop
   the old row.
4. **Route + template** — `POST /learned/fix`; a `<details>` "Fix with Claude" box beside each Forget (not checked
   pages); "(fixed by you: …)" on fixed rows; error/notice shown. Tests in test_web with a stub fixer.
5. **Verify** — test_rulefix, test_rules, test_web, test_answers, test_fieldfix, test_db; README line.
