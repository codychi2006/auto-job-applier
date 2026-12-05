# Per-resume Experience Library Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Link experiences to resumes, run extraction on any resume, replace a resume's file and rewrite its entries.

**Architecture:** New nullable `experiences.resume_id` column (migration). DB helpers for the active library,
replacing a resume's entries, and replacing a resume's file. New routes `/resumes/{rid}/extract` and
`/resumes/{rid}/replace`; `/library/import` rewrites the resume's entries.

**Tech Stack:** Python, FastAPI, Jinja2, SQLite, pytest.

**Spec:** `docs/superpowers/specs/2026-12-05-per-resume-library-design.md`

## Global Constraints
- Do not modify `app/filler.py` or the fill/queue routes in `app/main.py`.
- Hand-added entries (`resume_id IS NULL`) are never deleted by extraction.

## Review Focus
- Replace with an unreadable file: resume row, file and entries unchanged; new upload deleted (Task 3 test).
- Editing a resume-linked entry through the form keeps `resume_id` (Task 1 test).
- Import for a resume whose drafts were all unchecked: that resume's old entries are removed (Task 3 test).
- Older database without the column: migration adds it, old rows read as hand-added (Task 1 test).
- Replacing a resume clears only jobs scored against *that* resume (Task 1 test).

---

### Task 1: DB layer

**Files:** Modify `app/db.py`; Test `tests/test_resume_library.py`

**Produces:**
- `MIGRATIONS` gains `("experiences", "resume_id", "INTEGER")`.
- `save_experience(data, exp_id=None)` — insert honours `data["resume_id"]`; update never changes `resume_id`.
- `list_experiences()` — all rows plus `resume_filename` (LEFT JOIN resumes).
- `active_experiences()` — rows where `resume_id IS NULL` or `resume_id` = default resume id.
- `replace_resume_experiences(resume_id: int, items: list[dict]) -> int` — delete linked, insert items, return count.
- `replace_resume_file(resume_id: int, filename, path, text) -> str | None` — update row, set `uploaded_at`,
  clear `jobs.scored_resume_id` where equal; return the old path.

- [ ] Tests: `test_migration_adds_resume_id`, `test_edit_keeps_resume_link`,
  `test_replace_resume_experiences_keeps_hand_added_and_other_resume`, `test_active_experiences_default_plus_manual`,
  `test_replace_resume_file_clears_only_its_scores`. Run, see fail, implement, pass, commit.

### Task 2: AI callers use the active library

**Files:** Modify `app/main.py` (feedback, cover letter, general feedback, answer draft calls), `app/prescore.py`.
- [ ] Test `test_prescore_ignores_non_default_resume_entries`; swap `list_experiences()` for `active_experiences()`
  in those calls only. Commit.

### Task 3: Routes and pages

**Files:** Modify `app/main.py`, `app/templates/resumes.html`, `app/templates/library.html`; Test `tests/test_resume_library.py`
- `_start_extract(rid)` helper used by upload, extract and replace (`run_bg("library", ...)`, drafts keyed by rid).
- `POST /resumes/{rid}/extract`, `POST /resumes/{rid}/replace` (file upload; 404 for unknown rid; 400 + cleanup on ResumeError).
- `/library/import` calls `replace_resume_experiences(rid, kept)`.
- Resumes page: per-row Extract and Replace forms. Library page: draft header names the resume and warns that
  saving replaces its entries; table gets a "From" column.
- [ ] Tests (with `ai.extract_library` monkeypatched and `run_bg` run inline): `test_extract_route_queues_drafts`,
  `test_replace_route_swaps_file_and_text`, `test_replace_bad_file_leaves_resume`, `test_import_rewrites_linked_entries`,
  `test_import_none_kept_clears_linked`. Run full suite. Commit.
