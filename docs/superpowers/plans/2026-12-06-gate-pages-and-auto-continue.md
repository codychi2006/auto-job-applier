# Gate Pages and Auto-Continue Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Consent-only / sign-in choice pages are handled as unknown pages; after C handles a paused page the run notices, learns and continues.
**Spec:** `docs/superpowers/specs/2026-12-06-gate-pages-and-auto-continue-design.md`

### Task 1: `filler.is_gate`, next_page, `_open` routing
- [ ] Tests: is_gate true for lone privacy checkbox, false with a text field or a non-consent checkbox; runner `_open` with gate fields uses remembered/Claude step and never plans the checkbox; gate with no answer pauses with UNEXPECTED_PAGE.
- [ ] FAIL → implement → PASS → commit.

### Task 2: tick boxes
- [ ] Tests (browser): act fills `[("I confirm…", "!check")]` ticks it then clicks; recorder records checked state; learn_from keeps ticked consent box as `!check`; Claude `check` key accepted only for checkbox inputs.
- [ ] FAIL → implement → PASS → commit.

### Task 3: notice C moved on
- [ ] Tests: paused unexpected page, fingerprint changes → learned pattern saved (source you) and slot continues to `ready`/`done` without Continue; Continue cancels the watch; 30-minute cap (monkeypatched) stops watching.
- [ ] FAIL → implement → PASS → full suite → commit.
