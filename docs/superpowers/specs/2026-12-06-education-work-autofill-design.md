# Auto-fill Education and Work Experience from the resume

Status: answers from C folded in (skip and report, mark "Personal Project" on Review, use Workday's Autofill with
Resume). Awaiting C's approval.

## Intent

Application forms, Workday's above all, have repeatable **Education** and **Work Experience** sections. You
press "Add" once per degree or job, and each entry has its own School / Degree / Field of Study / GPA / dates, or
Job Title / Company / Location / dates / Role Description. Today the app treats those fields as one-off
questions. It can fill the first entry at most, and C retypes the resume by hand. C wants these sections filled
from the resume, with one entry per degree and one per job, taken from the experience library the app already
builds for each resume.

## Goals

- Fill **every education entry** in the library for the resume in use. Each degree gets its own entry, and the
  app presses the section's Add button as needed.
- Fill **Work Experience with jobs only** (library kind `work`) by default.
- On the Review page, **ask whether to include projects and leadership roles** (library kinds `project`,
  `leadership`) for that application. They're unchecked by default. Checked ones are added when C saves.
- Show what was filled: the Review page lists the education and work entries the app put in.
- Work on Workday first, and on other sites that repeat sections the same way: a heading, an Add button, and a
  block of labelled fields per entry.

## Non-goals

- Skills, certifications, languages, websites or other repeatable sections (later, same machinery).
- Editing or deleting entries already on the form.
- Changing what's on C's resume. Only library entries marked "on my current resume" are used.

## Anti-goals (a failure even if it "works")

- **Duplicate entries.** Continue or Try again on a page that's already filled must not add a second copy of
  each job.
- **Invented data.** A field the library doesn't have (no GPA, no location) stays empty. Nothing is guessed.
- Clicking Submit or any final button. Only section "Add" buttons are clicked.

## Constraints and facts found

- Library entries (`experiences`) have `kind, title, org, start, end, bullets, skills, on_resume, resume_id`.
  `db.active_experiences()` returns the entries for the resume in use.
- Education entries keep degree and major together in `title` ("B.S. Computer Science"), with no GPA. Workday
  asks for them separately.
- Dates are free text ("May 2026", "2024", "Present").
- Workday dates are month/year pieces (`dateSectionMonth-input`, `dateSectionYear-input` inside a
  `dateInputWrapper`). Other sites use `type=month`, `type=date`, or text such as "MM/YYYY".
- Workday marks sections with `data-automation-id`, such as `educationSection` and `workExperienceSection`. The
  Add button is a button with text "Add" or "Add Another" inside the section. Field automation ids include
  `jobTitle`, `company`, `location`, `currentlyWorkHere`, `school`, `degree`, `fieldOfStudy`, `gpa` and
  `description`, and labels name them too.
- Dropdown, search box and date handling already exist in `filler.py` (`_choose`, listbox/combobox, profile
  matching). Reuse them.

## Approaches considered

1. **Find sections by heading and fill blocks by label (picked by C).** Locate the section by Workday's
   automation id or by a heading such as "Education", "Work Experience" or "Employment". Press its Add button
   until there are enough entry blocks, then fill each block's fields by label. Most reliable on Workday and
   works on similar sites.
2. Workday only, by automation ids. Simpler but useless on other sites.
3. Treat the fields as normal questions. Can't handle more than one entry.

## Design

### Library data
- Add optional fields to extraction (`ExperienceDraft` and the `experiences` table): `degree`,
  `field_of_study` and `gpa` for education, and `location` for work. The extraction instructions ask for them
  and use `''` when unknown.
- For entries extracted before this change, a **heuristic splits `title`** into degree and field when those are
  empty. It looks for degree words (B.S./B.A./Bachelor…, M.S./Master…, Ph.D., Associate…) and treats "in X",
  "of X" or the rest as the field. The Library page shows the new fields so C can correct them. The existing
  re-extract action fills them properly.

### Dates
- `parse_month_year(text) -> (month|None, year|None, present: bool)` handles "May 2026", "05/2026", "2026-05",
  "2026", "Present", "Current" and "Expected May 2027".
- Writing a date into a form: Workday month and year pieces are typed separately. `type=month` gets "YYYY-MM",
  `type=date` gets "YYYY-MM-01", and a text input gets "MM/YYYY". An end date of "present" checks the "I
  currently work here" box when there is one and leaves To empty.

### Finding sections and entries (`filler.py`)
- `find_sections(page) -> {"education": Section, "work": Section}`. A section is a container element, its Add
  button and its current entry blocks.
  - Container: Workday's `[data-automation-id=educationSection|workExperienceSection]`. Otherwise the smallest
    element that holds a heading matching `/^education$/i` or `/work experience|employment( history)?|experience/i`
    and an Add button.
  - Entry blocks: Workday's numbered sub-panels inside the container (each starts with its own heading, such as
    "Work Experience 1"). Otherwise the groups of fields between successive entry headings, or fieldsets.
- Fields inside these sections are **left out of the normal questions** so they aren't asked one by one. The
  scan tags them, and `plan_fill` skips them.

### Filling
- Entries to fill: education entries in library order (newest end date first, as the library already orders
  them), plus jobs, plus any projects or leadership roles C ticked.
- For each section: if it has fewer blocks than entries, press Add until it has enough (one at a time, waiting
  for the new block). **Blocks that already have content are matched to entries by title/school and skipped**,
  which prevents duplicates on Continue. Empty blocks are filled in order.
- Within a block, fields are matched by automation id, then label. Work: Job Title ← title, Company ← org,
  Location ← location, From/To ← dates, "currently work here" ← present, Role Description ← bullets joined one
  per line. Education: School ← org, Degree ← degree (dropdown via the existing best-match, so B.S. → Bachelor's),
  Field of Study ← field_of_study, GPA / Overall Result ← gpa, From/To ← dates.
- Anything that can't be filled (no matching dropdown choice, missing Add button) goes into the existing
  problems list shown on the Review page. Nothing else stops.
- When: education and jobs are filled during **prefill** (before review), like profile values. Ticked projects
  and leadership roles are filled on **Save and fill**.

### Projects and leadership roles with no company
- Company ← the entry's `org`. If it has none, "Personal Project" for a project (or the title for leadership).
  It's **marked on the Review page** ("Company set to 'Personal Project' for …"). *(C's choice)*

### "Autofill with Resume" (Workday's start box)
- When the Apply box offers **Autofill with Resume** and the app has a resume file for this job, pick it instead
  of Apply Manually. (Today `_apply_candidates` ranks "Apply Manually" first. That flips when a resume is
  available. With no resume file, Apply Manually as now.)
- After sign-in, the autofill page has only a resume upload and a Continue/Next button. The app uploads the
  resume (the one chosen for the job, as today's prefill does) and moves on by itself. A page whose only field is
  a resume upload isn't shown for review. The worker uploads it and steps to the next page, like `next_page`
  does after a save.
- Workday then pre-fills My Information, Education and Work Experience from the resume. The app's pass afterwards
  **fixes what's missing**: profile fields that are empty get filled (already true), and the section fill above
  completes matched entries and adds missing ones. *(C's request: "use the resume, then fix if necessary")*

### Review page
- An "Education" box and a "Work Experience" box list what was filled ("B.S. Computer Science, Stony Brook
  University, 2023–2027"). Below the jobs: "Also add these to Work Experience?" with an unchecked checkbox per
  project and leadership role.
- These boxes show only on pages that have such sections.

### Tests
- Fixture: a Workday-like page with Education and Work Experience sections, Add buttons that create numbered
  blocks, month/year date pieces, a Degree dropdown, a "currently work here" checkbox and a Role Description.
- Cases: two degrees and two jobs fill two blocks each, and the Add count is right. Continue on a filled page adds
  nothing. A ticked project becomes a third work entry on save. Date parsing table. Title split heuristic.
  Missing GPA stays empty. Fields inside the sections aren't asked as questions.

## Calls made (to check)
- **Which entries:** `active_experiences()` entries with `on_resume = 1`, including hand-added ones marked as on
  the resume. *(my call)*
- **Ticked projects** are remembered for that job (all its pages, and Continue / Try again). They aren't a saved
  default for other jobs. *(my call)*

## Left to the builder
- Exact heuristics for entry-block boundaries on non-Workday sites.
- Wait times after Add.
- Library page layout for the new fields.
