# AI fallback for odd fields and unmatched choices, Enter on search boxes

## Why
Forms ask the same things in different shapes. HRT's Greenhouse form (embed `for=wehrtyou&token=8052083`) is the
example C gave: GPA is a dropdown of ranges, "Reminder that you can only apply for one role" is a dropdown meaning
"I understand", School / current employer / high school are type-to-search boxes, and the GPA write-in box has no
label. Today a saved or profile answer that doesn't text-match a choice is dropped (C picks on Review) or fails at
fill time ("Couldn't pick X"), and Workday search boxes only get Enter when typing shows no list at all.

## Goals
1. **Plain question.** For a field whose wording has no saved answer yet (or that has no label), Claude reads the
   label, the text around it and the choices, and writes one plain, self-contained question. Review shows it (the
   site's own label in small text). Answers are saved under the plain question.
2. **Remember the wording.** "This wording means that question" is stored (`question_aliases`), so Claude is asked
   once per wording; with Claude off, stored aliases still apply.
3. **AI picker.** When a saved answer or profile value doesn't text-match the choices, Claude picks the choice that
   means the same, or none. Used while planning (saved answers, profile values) and while filling (dropdown or search
   results with no text match: Workday School/Degree/Field of Study, Skills).
4. **Not sure = no guess.** "None" leaves the field for Review, as today.
5. **3-confirmation rule kept.** Accepting a choice fitted from a saved answer counts as confirming that saved answer
   (not a change), so it still reaches auto-fill after 3 confirmations in a row.
6. **Enter on search boxes.** Workday search boxes: type, press Enter, wait for the results to change, then pick.
   Other type-to-search boxes wait up to ~3s for results before falling back to Enter.

## Non-goals
Inputs the scanner can't see (clickable cards, sliders, star ratings). A Claude agent per application driving its own
tab (asked about; separate project if wanted).

## Anti-goals
Inventing a choice not in the list; picking a near-miss skill ("Java" for "JavaScript"); slowing every field with
Claude calls (only new wordings and text-match misses call Claude, cheap scoring model).

## Approaches
- **Chosen: fallback hooks.** Keep text matching first; Claude only on misses; one module-level picker hook in
  filler so dropdown, sections and skills code all use it without threading a parameter through every call.
- Claude on every field: simplest, but slow and costly on 30-field forms.
- Rules only (GPA ranges, acknowledgments): cheap but never ends; C asked for AI.

## Decided
Fast scoring model; planning-time AI runs in the run's existing parallel lookup pool; fill-time picks run on the
browser thread (rare) and are cached per (question, answer, choices).
