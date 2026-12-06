# Education and Work Experience Auto-fill Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fill Workday-style repeatable Education and Work Experience sections from the experience library, one
entry per degree or job, and prefer Workday's "Autofill with Resume". Fix entries Workday already made instead of
duplicating them.

**Architecture:** A new module `app/sections.py` holds the pure logic (date parsing, title splitting, matching,
choosing entries) and the browser logic (find sections, press Add, fill blocks). `filler.py` hooks it in. It
tags fields inside sections so `plan_fill` skips them, and the prefill and save fills call it. `runner.py` carries
the section results and ticked extras on the `Slot`. The Review page shows them.

**Tech Stack:** Python 3, Playwright (sync), FastAPI + Jinja, SQLite, pytest.

**Spec:** `docs/superpowers/specs/2026-12-06-education-work-autofill-design.md`

## Global Constraints

- Never click Submit or any final button. The only new clicks are a section's "Add"/"Add Another" button, "Autofill with Resume", and Next/Continue on the resume-only upload page.
- Never invent data. A field the library lacks stays empty. The one exception: Company becomes "Personal Project" for a project, or the title for a leadership role, and it's marked on Review.
- Never delete or overwrite non-empty fields on the form.
- Entries used: `db.active_experiences()` rows with `on_resume = 1`. Work = kind `work`. Extras = kinds `project`, `leadership`, unticked by default.
- Close match threshold: token-overlap similarity ≥ 0.6.

## Review Focus

1. Continue / Try again on a page that's already filled → no new Add clicks, no duplicates (Task 4 test `test_refill_adds_nothing`).
2. Workday's parsed entry worded differently ("Software Eng. Intern") → treated as the same entry, empty fields filled (Task 3 `test_match_close_wording`, Task 4 `test_fixes_matched_block`).
3. Library entry with end "Present" → "currently work here" ticked, To left empty (Task 4 `test_present_job`).
4. No resume file → Apply Manually as before (Task 6 `test_no_resume_keeps_apply_manually`).
5. Page with no such sections → nothing shown, nothing clicked (Task 4 `test_no_sections_noop`).

---

### Task 1: Library fields degree / field_of_study / gpa / location

**Files:**
- Modify: `app/ai_models.py` (ExperienceDraft), `app/ai.py` (`extract_library` instructions), `app/db.py` (schema, MIGRATIONS, EXP_COLS), `app/templates/library.html`, `app/main.py` (library save keys)
- Test: `tests/test_resume_library.py`

**Interfaces:**
- Produces: `experiences` columns `degree, field_of_study, gpa, location` (TEXT, default ''). `ExperienceDraft` has the same optional `str = ""` fields.

- [ ] Step 1: Failing test `test_library_keeps_education_fields`: `replace_resume_experiences(rid, [{"kind":"education","title":"B.S. Computer Science","org":"SBU","degree":"B.S.","field_of_study":"Computer Science","gpa":"3.8", ...}])`, then `active_experiences()[0]["gpa"] == "3.8"`. Also a draft without the new keys still saves.
- [ ] Step 2: Run `pytest tests/test_resume_library.py -k education_fields`. Expected FAIL.
- [ ] Step 3: Add the columns (MIGRATIONS entries), the model fields with defaults, the extraction instruction ("for education give degree, field_of_study, gpa; for work give location"), and Library form inputs.
- [ ] Step 4: Run the test → PASS. Run the full `tests/test_resume_library.py` → PASS.
- [ ] Step 5: Commit `feat: degree, field of study, GPA and location in the experience library`.

### Task 2: Pure helpers in `app/sections.py`

**Files:**
- Create: `app/sections.py`
- Test: `tests/test_sections.py`

**Interfaces:**
- Produces:
  - `parse_month_year(text: str) -> tuple[int|None, int|None, bool]` (month, year, present)
  - `split_degree(title: str) -> tuple[str, str]` (degree, field)
  - `similarity(a: str, b: str) -> float` (token overlap on normalized words: |A∩B| / max(|A|,|B|), with abbreviations normalized: eng→engineering, sw→software, univ→university, "b.s."→"bs")
  - `@dataclass Entry(kind: str, values: dict[str, str], present: bool, label: str, note: str | None)`. `values` keys: work `title, company, location, start, end, description`. Education `school, degree, field, gpa, start, end`.
  - `entries_for(exps: list[dict], extras: set[int]) -> tuple[list[Entry], list[Entry], list[dict]]` returns (education, work, offerable extras). Work = kind work plus extras whose id is in `extras`. A missing org on an extra sets company to "Personal Project" (project) or the title (leadership), with `note` explaining it.

- [ ] Step 1: Failing tests:
  - `test_parse_month_year`: table `("May 2026",(5,2026,False))`, `("05/2026",(5,2026,False))`, `("2026-05",(5,2026,False))`, `("2026",(None,2026,False))`, `("Present",(None,None,True))`, `("Expected May 2027",(5,2027,False))`, `("",(None,None,False))`.
  - `test_split_degree`: `"B.S. Computer Science"→("B.S.","Computer Science")`, `"Bachelor of Science in Computer Science"→("Bachelor of Science","Computer Science")`, `"Ph.D., Physics"→("Ph.D.","Physics")`, `"Computer Science"→("","Computer Science")`.
  - `test_match_close_wording`: `similarity("Software Eng. Intern Acme","Software Engineering Intern Acme Corp") >= 0.6`, `similarity("Barista Starbucks","Software Engineering Intern Acme") < 0.6`.
  - `test_entries_for`: only `on_resume=1`. Work excludes projects unless their id is in extras. An extra project with org "" gets company "Personal Project" and a note. Education uses the stored degree/field and falls back to `split_degree(title)`. Description = bullets joined with "\n".
- [ ] Step 2: Run `pytest tests/test_sections.py`. Expected FAIL (module missing).
- [ ] Step 3: Implement those functions.
- [ ] Step 4: Run → PASS.
- [ ] Step 5: Commit `feat: helpers for education and work entries`.

### Task 3: Find sections and fill blocks (browser) in `app/sections.py`

**Files:**
- Modify: `app/sections.py`
- Create: `tests/fixtures/forms/sections.html` (Workday-like: `educationSection` and `workExperienceSection` containers, each with an "Add" button that appends a numbered block with labelled inputs. Work block: Job Title, Company, Location, a "I currently work here" checkbox, From/To as `dateSectionMonth-input`/`dateSectionYear-input` pairs, Role Description textarea. Education block: School, Degree listbox (Bachelor's Degree/Master's Degree), Field of Study, Overall Result (GPA), From/To year inputs. `#prefilled` query adds one work block already filled "Software Eng. Intern" / "Acme" with empty dates.)
- Test: `tests/test_sections.py`

**Interfaces:**
- Consumes: Task 2 helpers. From `filler`: `_choose`, `Field`, `DROPDOWNS`.
- Produces:
  - `SECTION_ATTR = "data-aja-section"`. `tag_sections(page) -> None` marks every input/select/textarea/dropdown inside a section container with `data-aja-section="education|work"`.
  - `fill_sections(page, education: list[Entry], work: list[Entry]) -> SectionReport`
  - `@dataclass SectionReport(filled: list[str], fixed: list[str], unmatched: list[str], problems: list[str], notes: list[str])`
- [ ] Step 1: Failing tests (real Chromium, like `tests/test_dropdowns.py`'s `session` fixture):
  - `test_fills_two_degrees_two_jobs`: after `fill_sections`, there are 2 education and 2 work blocks, with the values in the right inputs and Degree "Bachelor's Degree" for "B.S.". `report.filled` has 4 labels.
  - `test_present_job`: the checkbox is ticked and the To fields are empty.
  - `test_fixes_matched_block` (with `#prefilled`): the existing block isn't duplicated (2 work blocks total for 2 jobs), its dates get filled, and its title stays "Software Eng. Intern". `report.fixed` names it.
  - `test_unmatched_block_reported`: a prefilled block "Barista / Cafe" plus 1 library job → Barista is untouched and listed in `report.unmatched`.
  - `test_refill_adds_nothing`: calling `fill_sections` twice → the block count is unchanged the second time.
  - `test_no_sections_noop`: on `greenhouse.html`, returns an empty report and clicks nothing.
- [ ] Step 2: Run → FAIL.
- [ ] Step 3: Implement. Section container: Workday automation id, otherwise the smallest ancestor of a heading matching `/^education$/i` or `/work experience|employment/i` that contains an Add button (text `/^add( another)?$/i`). Blocks: direct child panels that hold inputs (Workday: elements whose own heading matches `/(education|work experience) \d+/i`). Within a block, find a field by automation id (`jobTitle, company, location, currentlyWorkHere, description, school, degree, fieldOfStudy, gpa`) and then by label regex. Write each date piece only if empty.
- [ ] Step 4: Run → PASS.
- [ ] Step 5: Commit `feat: fill repeatable Education and Work Experience sections`.

### Task 4: Hook into scan, plan, prefill and save

**Files:**
- Modify: `app/filler.py` (SCAN_JS adds `section: el.closest('[data-aja-section]')?.dataset.ajaSection || ''`, `Field.section: str = ""`, `plan_fill` skips fields with `section`, `BrowserSession.prefill_job` / `fill_job` take `sections: tuple[list[Entry], list[Entry]] | None = None` and return `(problems, SectionReport|None)`, and `open_job`/`next_page` call `tag_sections(page)` before scanning)
- Modify: `app/runner.py` (`Slot.sections: SectionReport|None`, `Slot.extras: set[int]`, a `_entries()` helper using `db.active_experiences()` + `entries_for`, prefill passes education + work. `save_review` reads ticked `extra_<id>` from the form, adds them to `slot.extras`, and passes only the extra entries to `fill_job`. Report problems join the existing problems flow.)
- Test: `tests/test_multipage.py` (fake session) and `tests/test_sections.py`

**Interfaces:**
- Consumes: Task 3 `tag_sections`, `fill_sections`, `SectionReport`. Task 2 `entries_for`, `Entry`.
- Produces: `Slot.sections`, `Slot.extras`, and the form keys `extra_<experience id>`.
- [ ] Step 1: Failing tests:
  - `test_section_fields_not_asked`: `plan_fill` with a Field `section="work"` → not in `plan.questions` and not in `plan.known`.
  - `test_prefill_passes_entries` (fake session records `sections` arg): with a seeded library of 1 education + 1 job + 1 project (on_resume), prefill gets 1 education and 1 work.
  - `test_ticked_extra_filled_on_save`: posting `extra_<project id>=on` → `fill_job` gets that project as a work entry, and `slot.extras` holds its id.
  - Fakes that return `None` keep working.
- [ ] Step 2: Run → FAIL.
- [ ] Step 3: Implement.
- [ ] Step 4: Run these, then the full suite (`timeout 580 python -m pytest -q`) → all PASS.
- [ ] Step 5: Commit `feat: fill education and work entries during prefill and save`.

### Task 5: Review page boxes

**Files:**
- Modify: `app/templates/review_form.html`, `app/main.py` (pass `extras_offer` = offerable extras from `entries_for`)
- Test: `tests/test_web.py`

- [ ] Step 1: Failing test `test_review_shows_sections_and_extras`: a slot with `sections=SectionReport(filled=["B.S. Computer Science, SBU"], fixed=["Software Eng. Intern, Acme"], unmatched=["Barista, Cafe"], problems=[], notes=[])` and one library project → the page shows "Education", the filled label, "fixed" wording, "On the form but not in your library", and an unchecked `name="extra_<id>"` checkbox.
- [ ] Step 2: Run → FAIL.
- [ ] Step 3: Implement the boxes. They show only when `slot.sections` has anything or extras exist and the page has sections.
- [ ] Step 4: Run → PASS.
- [ ] Step 5: Commit `feat: show education and work entries on the Review page`.

### Task 6: Prefer "Autofill with Resume" and pass the resume-only page

**Files:**
- Modify: `app/filler.py` (`_apply_candidates(page, tried, prefer_autofill: bool)` ranks text `/autofill with resume/i` first when true, otherwise "manual" first as now. `APPLY_JS` good-regex gains `autofill with resume`. `reach_form` and `open_job` get `prefer_autofill` = whether the job has a resume file.)
- Modify: `app/runner.py` (in `_plan`: when every field is a file input and `plan.resume_selector` is set, prefill uploads the resume and queues `_next` instead of becoming ready)
- Create: `tests/fixtures/forms/workday_autofill.html` (box with "Autofill with Resume" and "Apply Manually". Autofill leads to a page with a resume `input type=file` and a Next button, which leads to a form with Given Name(s).)
- Test: `tests/test_apply_click.py`, `tests/test_multipage.py`

- [ ] Step 1: Failing tests:
  - `test_autofill_chosen_when_resume`: `open_job(job, ...)` with prefer_autofill → lands on the upload page (fields == [Resume file]).
  - `test_no_resume_keeps_apply_manually`: without a resume → Apply Manually path.
  - `test_resume_only_page_skips_review` (fake session): fields `[Field("#cv","Resume","file")]` → prefill called with the resume, then `next_page` called, and the slot never shows "ready" for that page.
- [ ] Step 2: Run → FAIL.
- [ ] Step 3: Implement. `BrowserSession.open_job(job, prefer_autofill: bool = False)` keeps fakes that take `open_job(job)` working: the runner passes it only if the session's signature accepts it (use `inspect.signature`).
- [ ] Step 4: Run these, then the full suite → PASS.
- [ ] Step 5: Commit `feat: use Workday's Autofill with Resume, then fix what it missed`.

### Task 7: Verify and PR

- [ ] Full suite: `timeout 580 python -m pytest -q` → 0 failures (paste the count).
- [ ] Open the PR with the attribution header, assign codychi2006, subscribe to it.
