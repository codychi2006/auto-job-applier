# What goes to Claude: privacy filter

## Why
C wants to say truthfully, and make true, what personal data leaves their computer. Every Claude call
should carry only what the task needs.

## What reached Claude before (inventory)
| Call | Personal data in it |
|---|---|
| score_fit, resume_summary, resume_feedback, cover_letter, draft_answer, ai_tone, extract_library | raw resume text, including its header (name, email, phone, links) |
| cover_letter | "Candidate name: First Last" |
| read_page | Profile keys only for contact details (already); school/degree/major/grad date/GPA values; up to 50 saved short answers minus address/phone/name/birth ones (already) — **but including gender, race, veteran, disability answers**; the page outline shows a picked option ("now: Hispanic or Latino"); rule notes quote saved answers |
| pick_choice | the intended answer, including demographic answers |
| fix_field | the intended value and what the box holds now (can be phone or email) |
| classify_page, follow_instruction, interpret_field, match_question, grade_answer, fix_rule | labels, page text, question texts, C's own instruction or essay — no stored personal values |

## Goals
- Name, email, phone and profile links never reach Claude, whichever call is made, now or in future features.
- Demographic / voluntary self-identification answers (gender, pronouns, race/ethnicity, veteran, disability,
  sexual orientation, age/birth date, religion, marital status) never reach Claude. They are filled only from
  saved answers by local matching.
- README says plainly what goes to Claude and what stays local.

## Non-goals
- No change to school, degree, major, grad date, GPA, city, work authorization: scoring and answers need them.
- No encryption of the local database.

## Approaches
1. **Per-call scrubbing** — edit each prompt builder. Precise, but every new call must remember it.
2. **One filter in `_call` (chosen)** — every call's user and context text pass through `privacy.redact`
   with the stored Profile. Static instructions are untouched. A new feature can't skip it. Placeholders are
   deterministic, so prompt caching still works.
3. **Local model for sensitive steps** — too heavy for this app.

## Design
- `app/privacy.py`:
  - `redact(text, profile)`: replaces the Profile's email, phone (any formatting, matched by its digits),
    full name, first and last name as whole words, and LinkedIn/GitHub/website URLs with `[email]`, `[phone]`,
    `[name]`, `[linkedin]`, `[github]`, `[website]`; also any other email address and phone-shaped number.
  - `restore(text, profile)`: puts `[name]` back (for the cover letter).
  - `sensitive(text)`: True for a demographic / self-identification question.
- `ai._call` redacts `user` and `context` with `db.get_profile()` (no profile → pattern-only redaction).
- `cover_letter` sends no name; asks to sign as `[name]`; the result's text gets the real name put back locally.
- `read_page`: saved answers to sensitive questions are left out; `READ_INSTRUCTIONS` says to use `ask` for a
  sensitive question with no rule, never guess.
- Page outline (`pagemap.control_line`): a sensitive control shows only `filled`/`empty`, never its state.
- Rule notes (`readpage.notes_for`): a sensitive question's note says it's answered from saved answers, no value.
- `runner._pick`: a sensitive question never goes to Claude; local `rules.saved_pick` only.
- `fix_field`: for a sensitive label, intended/current go as `[private]`.

## Left to the builder
Exact regex lists; placeholder spelling.
