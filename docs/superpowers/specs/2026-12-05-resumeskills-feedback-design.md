# ResumeSkills for resume feedback (short design)

## Intent
All resume advice the app gives should follow the playbooks in
[Paramchoudhary/ResumeSkills](https://github.com/Paramchoudhary/ResumeSkills) (MIT) instead of only the app's
short built-in instructions.

## Scope
- Goals: general resume feedback (Resumes page), per-job cut/replace/add/grow feedback, cover letters.
- Non-goals: fit scoring, library extraction, application question answers, the filler, queue and resume-replace code.
- Anti-goal: the skills must never make Claude invent facts. The person chose **strict**: the app's HONESTY rule
  wins over the skills' "estimate numbers when you don't have them" advice. Where a metric would help, Claude says
  so (in the reason) instead of writing a number.

## Approaches
1. **Vendor the skill files and send the relevant ones with each call (picked).** Same behaviour on Claude Code
   and the API key; real skill text, easy to update. Costs ~10k extra input tokens per feedback call (cached on the API).
2. Condense into a page of rules: cheaper, but a paraphrase that drifts from upstream.
3. Install as Claude Code skills: the app deliberately runs Claude Code with skills off, and the API fallback
   wouldn't get them.

## Design
- `app/resumeskills/` holds verbatim copies of the used `SKILL.md` files (named `<skill>.md`), upstream `LICENSE`,
  and a `README.md` with the source URL and commit (`74ae19e`) and how to refresh.
- `app/resumeskills/__init__.py`: `guidance(names) -> str` loads the files and wraps them with a preamble:
  these are reference playbooks; use their frameworks and checklists; ignore their output templates, scores and
  estimation techniques; the response schema and the honesty rule override them. Ends with the HONESTY rule restated.
- Skill sets:
  - general feedback: resume-bullet-writer, resume-quantifier, resume-ats-optimizer
  - per-job feedback: the above + resume-tailor
  - cover letter: cover-letter-generator
- `ai._call` gets an optional `guidance` argument, sent as its own cached system block between the instructions and
  the resume context, so the static skill text is a stable cache prefix.
- `FEEDBACK_INSTRUCTIONS` and the cover letter instructions add one line pointing at the playbooks; the output
  schemas don't change, so templates and the database are untouched.
- Tests: guidance loads every listed skill, includes the license-required attribution, and states that HONESTY wins;
  `resume_feedback` (job and general) and `cover_letter` send the right skills; other calls send none.

## Left to the builder
Exact preamble wording.
