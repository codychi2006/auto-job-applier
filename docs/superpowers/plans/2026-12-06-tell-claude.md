# Tell Claude what to do — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** A box on Review / paused pages where C tells Claude what to do; the checked steps run in the tab and are
saved as a per-site page rule the app replays without Claude.

**Architecture:** Claude returns a list of `PageStep`s; `runner.check_steps` validates them against the page
snapshot; `BrowserSession.do_steps` runs them; `page_patterns` stores them (`action="steps"`, `steps` JSON);
`Run._replay` runs a saved rule before a page is prepared.

**Tech Stack:** Python, FastAPI, Jinja, Playwright, SQLite, pydantic.

**Spec:** `docs/superpowers/specs/2026-12-06-tell-claude-design.md`

## Global Constraints
- Never press a control matching `filler.FINAL_WORDS`; never type into a password box.
- Values typed into the page are never sent to Claude.
- Storage: `page_patterns` only (new column `steps TEXT DEFAULT '[]'`).

## Review Focus
- Claude names a button that isn't on the page → refused, nothing runs, C sees why.
- Claude asks to type into a password box → refused.
- A saved rule whose click no longer finds its button → rule forgotten, page prepared normally.
- Replay must not loop: a rule runs at most once per page visit.
- Claude off / failing → C gets a plain message; the form stays ready.

---

### Task 1: Models, AI call, storage
**Files:** `app/ai_models.py`, `app/ai.py`, `app/db.py`; Test: `tests/test_tell.py`
**Produces:** `PageStep(do: Literal["click","type","tick","choose","upload_resume"], target: str = "", value: str|None, profile_key: str|None)`,
`PageSteps(steps: list[PageStep], note: str)`; `ai.follow_instruction(snap, instruction, questions, profile_keys, client=None) -> PageSteps`;
`db.save_page_pattern(..., steps=None)`; `_pattern` decodes `steps`.
- [ ] Test: `follow_instruction` sends the instruction, buttons and question labels, returns the parsed steps (FakeClient).
- [ ] Test: saving a pattern with steps round-trips through `page_pattern` and `page_patterns()`.
- [ ] Implement, pass, commit.

### Task 2: Step checking
**Files:** `app/runner.py`; Test: `tests/test_tell.py`
**Produces:** `check_steps(steps, snap, questions, profile, has_resume) -> (list[dict], str|None)`; each dict is
`{"do", "target", "value", "profile_key"}`, a literal equal to a Profile value becomes that key; error string on refusal.
- [ ] Tests: final click refused; button not on page refused; password box refused; type with profile key with no
  value refused; choose with value not in options refused; literal email → profile_key "email"; upload_resume
  without resume refused; empty list refused.
- [ ] Implement, pass, commit.

### Task 3: Running steps in the browser
**Files:** `app/filler.py`; Test: `tests/test_tell.py` (browser, fixture `tests/fixtures/forms/tell.html`)
**Produces:** `BrowserSession.do_steps(job_id, steps: list[tuple[do, target, value]], resume_path=None) -> (outcome, fields)`
(values already resolved); clicks never follow up with Next; ends with the `read_tab` reading.
- [ ] Test: fixture with "Add work experience" button revealing a "Company" box; steps click + type → box has the text, outcome "next".
- [ ] Implement, pass, commit.

### Task 4: Run.tell and replay
**Files:** `app/runner.py`; Test: `tests/test_tell.py` (fake session)
**Produces:** `Run.tell(job_id, text) -> str` (what was done), raises `NotReady` with C's message; `Slot.fp`, `Slot.told`.
- [ ] Tests: tell on a ready form runs steps, saves rule with source "told", re-plans (state back to ready);
  tell on a paused unknown page runs steps and continues; refused steps raise NotReady and save nothing;
  a saved rule is replayed before planning with no Claude call and only once; a failing rule is forgotten.
- [ ] Implement, pass, commit.

### Task 5: Web
**Files:** `app/main.py`, `app/templates/review_form.html`, `app/templates/profile.html`; Test: `tests/test_tell.py`
- [ ] Test: POST `/review/{id}/tell` calls `run.tell` and redirects; Review page shows the box; Profile lists a steps rule.
- [ ] Implement, pass, full suite, commit.
