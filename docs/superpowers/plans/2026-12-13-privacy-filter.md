# Privacy filter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Name, email, phone, profile links and demographic answers never reach Claude.
**Architecture:** `app/privacy.py` holds `redact`, `restore`, `sensitive`; `ai._call` redacts every call; four
spots (cover letter, read_page context, outline/notes, pick/fix) handle demographic questions locally.
**Tech Stack:** Python, pytest, FakeClient.
**Spec:** docs/superpowers/specs/2026-12-13-privacy-filter-design.md

## Global Constraints
- Placeholders: `[name]`, `[email]`, `[phone]`, `[linkedin]`, `[github]`, `[website]`, `[private]`.
- School, degree, major, grad date, GPA, city stay unredacted.

## Review Focus
- Phone typed differently in the resume than in Profile ("631.555.0199" vs "(631) 555-0199"): still redacted.
- No Profile saved yet: pattern redaction still runs, no crash.
- A short first name that is a common word inside other words ("Al" in "Algorithms"): whole-word only, case-sensitive.
- GPA "3.85" and dates like "2027-05" are not mistaken for phone numbers.
- Cover letter comes back with `[name]`: real name is put back before it's shown or saved.

---

### Task 1: privacy module
**Files:** Create `app/privacy.py`; Test `tests/test_privacy.py`
**Produces:** `redact(text: str, profile: dict | None) -> str`, `restore(text: str, profile: dict | None) -> str`,
`sensitive(text: str) -> bool`.
- [ ] Tests: profile email/phone (other formatting)/full name/first+last whole words/links replaced; stray
  email and phone-shaped numbers replaced; "3.85", "2027-05", "Algorithms" untouched; `restore("Sincerely, [name]")`
  gives the full name; `sensitive` true for gender, pronouns, race, ethnicity, Hispanic/Latino, veteran,
  disability, sexual orientation, date of birth, age, religion, marital; false for "Are you authorized to work",
  "GPA", "School".
- [ ] Run, see fail; implement; run, pass; commit.

### Task 2: every call redacted
**Files:** Modify `app/ai.py` (`_call`, `cover_letter`); Test `tests/test_privacy.py`
- [ ] Tests: with a saved Profile, `score_fit` via FakeClient sends no email/phone/name in `system` or `messages`;
  `cover_letter` sends no name and returns text with the real name where Claude wrote `[name]`.
- [ ] `_call` redacts `user` and `context` with `db.get_profile()` (exceptions → `{}`).
- [ ] Run, pass; commit.

### Task 3: demographic answers stay local
**Files:** Modify `app/runner.py` (`_read_context`, `_pick`), `app/pagemap.py` (`control_line`),
`app/readpage.py` (`notes_for`), `app/ai.py` (`fix_field`, `READ_INSTRUCTIONS`); Test `tests/test_privacy.py`
- [ ] Tests: `control_line` for a "Gender" select with state "Female" shows " filled" and not "Female";
  `notes_for` gives no value for a sensitive question; `fix_field` with label "Veteran status" sends `[private]`
  in place of intended/current; `_read_context` drops a saved "Race" answer; `_pick` on a sensitive question never
  calls the picker.
- [ ] Implement; run, pass; commit.

### Task 4: README "What goes to Claude"
- [ ] Section listing what is sent, what is replaced, what stays local; commit.
