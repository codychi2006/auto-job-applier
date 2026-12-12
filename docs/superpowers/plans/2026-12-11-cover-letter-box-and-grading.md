# Cover letter box and answer grading Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A prefilled cover letter textbox on the review form that becomes an attached PDF on Save and fill, and a
"Grade it" button for written answers and cover letters.

**Architecture:** `app/coverpdf.py` turns text into a PDF. The runner drafts the job's cover letter in its thread
pool when a planned page has a cover upload and none is saved. `main.py` reads the `cover_text_{jid}` field on
save, stores it, writes the PDF and hands it to `save_review`. `ai.grade_answer` + `POST /jobs/{id}/grade` back
the Grade button.

**Tech Stack:** Python, FastAPI, Jinja, fpdf2, pytest.

**Spec:** `docs/superpowers/specs/2026-12-11-cover-letter-box-and-grading-design.md`

## Global Constraints
- PDF file name: `"<First> <Last> Cover Letter.pdf"` (`"Cover Letter.pdf"` with no name in the profile).
- Grade is one of `A B C D F`; at most 3 fixes. Not stored. HONESTY rule in the prompt.
- An empty cover box attaches nothing. Grading never blocks saving.

## Review Focus
- Claude text with curly quotes, em dashes, bullets: PDF must still be written (test in Task 1).
- Very long letter: wraps across pages, no crash (Task 1).
- No Claude (run without `interpret`) or no resume: no draft attempted, form still shows an empty box (Task 2).
- Required cover upload with no saved letter must not auto-continue (Task 2).
- Old "cover_{jid}" checkbox posts must not break: field removed from the template; save path keys on `cover_text_{jid}` only (Task 3).

---

### Task 1: Text to PDF
**Files:** Create `app/coverpdf.py`; Modify `requirements.txt` (add `fpdf2>=2.7`); Test `tests/test_cover_letter_box.py`
**Produces:** `write_pdf(text: str, path: Path) -> Path`; `file_name(profile: dict) -> str`
- [ ] Tests: `test_pdf_has_text` (pypdf extract contains a line of input), `test_pdf_handles_unicode_punctuation` (“quotes” — dash • bullet → file written, text contains `"quotes"`), `test_pdf_long_text_wraps_pages` (3000 words → ≥2 pages), `test_file_name` (`{"first_name":"Ada","last_name":"Lo"}` → `"Ada Lo Cover Letter.pdf"`, `{}` → `"Cover Letter.pdf"`).
- [ ] Run, see fail; implement (Helvetica 11pt, multi_cell, ASCII map then latin-1 replace); run, pass; commit.

### Task 2: Runner drafts the letter and respects required uploads
**Files:** Modify `app/filler.py` (FillPlan `cover_required: bool = False`, set from the file field's `required`), `app/runner.py`
**Consumes:** `ai.cover_letter(job, resume_text, library, profile)`; `db.save_feedback("cover_letter", {"text"}, job_id=)`
**Produces:** module alias `runner.cover_letter = ai.cover_letter`; `Run._draft_cover(slot)`; `Slot.cover_drafting: bool`
- [ ] Tests: `test_planned_cover_upload_drafts_letter` (fake `cover_letter`, run with interpret set, page with cover file → latest_feedback text saved), `test_no_draft_when_letter_saved`, `test_no_draft_without_claude`, `test_required_cover_without_letter_blocks_auto_continue`, `test_optional_cover_auto_continue_attaches_saved_letter`.
- [ ] Implement: in `_plan`, if `plan.cover_selector` and AI on and no saved letter → `self._pool.submit(self._draft_cover, slot)`. `_can_continue` returns False when `plan.cover_required` and no saved letter. Auto-continue (`save_review(job_id, {})`) passes the saved letter's PDF when `plan.cover_selector`.
- [ ] Run, pass; commit.

### Task 3: Review form box and save
**Files:** Modify `app/main.py` (`_cover_file`, `review_save`, new `POST /jobs/{id}/cover-letter/draft` JSON), `app/templates/_questions.html`
- [ ] Tests (web, fake run): `test_review_form_shows_cover_box_prefilled`, `test_save_with_cover_text_saves_and_attaches_pdf` (save_review receives a `.pdf` path whose text matches; latest feedback == posted text), `test_save_with_empty_cover_attaches_nothing`, `test_cover_draft_endpoint_returns_text`.
- [ ] Implement; `_cover_file(job_id, text=None)` writes PDF to `upload_dir()/cover_letters/<job_id>/<file_name>`.
- [ ] Run, pass; commit.

### Task 4: Grading
**Files:** Modify `app/ai_models.py` (`AnswerGrade{grade: Literal["A","B","C","D","F"], works: str, fixes: list[str], flags: list[ToneFlag]}`), `app/ai.py` (`grade_answer(question, answer, job, client=None) -> AnswerGrade`), `app/main.py` (`POST /jobs/{id}/grade` form `question`, `text` → JSON), templates (`_grade.html` JS helper; button under writing boxes, the cover box, and the job page cover letter).
- [ ] Tests: `test_grade_answer_prompt_has_question_and_answer` (fake client), fixes trimmed to 3; `test_grade_endpoint_json`; `test_grade_endpoint_empty_text_400`; `test_review_form_has_grade_buttons`.
- [ ] Implement; run, pass; commit.

### Task 5: Verify
- [ ] Full suite; README line for the two features; push; PR.
