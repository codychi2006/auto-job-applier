# Real questions only, with the right answer type

## Why
On HRT's Greenhouse form, Review showed "Which option do you select for this dropdown field?" several times. Each
react-select dropdown renders an invisible required-check input (`aria-hidden="true"`, `tabindex=-1`, opacity 0, a
`name`, no label). The scanner read each as an unlabelled text field; the PR 32 rewording turned the "Select..." text
beside it into that generic question. C also wants each question shown with the right kind of input.

## Goals
1. **Skip hidden helpers.** The scanner ignores inputs with `aria-hidden="true"`, and inputs with `tabindex=-1` that
   are fully transparent (opacity 0 on it or an ancestor within 3 levels). No AI cost.
2. **Not a question.** `ai.interpret_field` also returns `is_question`; a field Claude says needs no answer is left off
   Review and listed in one "Skipped, not questions" line. Remembered per wording in `question_aliases` (kind `skip`).
3. **Answer type.** `interpret_field` returns `answer_type`: yes_no | choice | search | date | number | text | writing.
   Stored with the alias. Review renders: yes_no -> Yes/No buttons (or the form's own choices if it has them);
   choice with choices -> dropdown; search -> text box with a note that it's typed into the site's search and the
   closest result picked; date -> date box; number -> number box; text -> text box; writing -> paragraph box.

## Non-goals
Missed questions and choices that don't stick (thread "Catch missed questions before finishing").

## Approaches
- **Chosen:** deterministic skip for the known widget pattern + Claude verdict/type riding on the existing rewording
  call (one call, remembered per wording).
- Claude on every field for a verdict: costly; the rewording call already runs for new wordings.
- Rules only: wouldn't catch other "not a question" text (instructions, reminders typed as fields).

## Decided
Claude-off: stored verdicts and types still apply; unknown fields behave as today. The Review "skipped" line lists the
site's wording so C can fill a wrongly skipped field in the tab.
