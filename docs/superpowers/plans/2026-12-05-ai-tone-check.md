# AI Tone Check Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** "Check AI tone" button on the Resumes page that flags AI-sounding resume lines with honest rewrites.

**Architecture:** new pydantic model + `ai.ai_tone(resume_text)` via `_call`; saved with `db.save_feedback("ai_tone", ..., resume_id)`;
shown via `db.latest_feedback_for_resume`; route `POST /resumes/ai-tone` runs in `run_bg("ai_tone", ...)`.

**Tech Stack:** FastAPI, Jinja2, SQLite, anthropic SDK (`_call`, FakeClient in tests).

**Spec:** docs/superpowers/specs/2026-12-05-ai-tone-check-design.md

## Global Constraints
- Rewrites only use facts in the resume (HONESTY).
- Card text includes: "AI detectors are unreliable" and that this only checks whether it sounds generic.
- Uses `_call` (shared gate) and works with the Claude Code backend.

## Review Focus
- Flagged line that isn't in the resume verbatim: still shown (quote as given) - no crash.
- Default resume switched: old check for the other resume not shown.
- Resume replaced: its check is gone.
- No resume: route returns the same 400 as General feedback.
- Empty flags list with level low: card renders "nothing flagged".

### Task 1: Model, AI call, storage
**Files:** app/ai_models.py, app/ai.py, app/db.py, tests/test_ai_tone.py
**Produces:** `AiTone{level: Literal["low","medium","high"], why: str, flags: list[ToneFlag]}`,
`ToneFlag{line, tell, rewrite}`; `ai.ai_tone(resume_text, client=None) -> AiTone`;
`db.latest_feedback_for_resume(kind, resume_id) -> dict|None`; `replace_resume_file` deletes `ai_tone` rows.
- [ ] Tests: `test_ai_tone_calls_claude_with_resume_and_honesty`, `test_latest_feedback_for_resume`,
      `test_replace_resume_clears_ai_tone` - RED, implement, GREEN, commit.

### Task 2: Route and page
**Files:** app/main.py, app/templates/resumes.html, app/templates/_ai_tone.html, tests/test_ai_tone.py
- [ ] Tests: `test_resumes_page_shows_tone_for_default_only`, `test_ai_tone_route_saves_result`,
      `test_ai_tone_route_needs_resume`, `test_tone_card_empty_flags` - RED, implement, GREEN, full suite, commit.
