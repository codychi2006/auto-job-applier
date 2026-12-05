# Claude through Claude Code — Design (short)

Date: 2026-12-04 · Owner: C · Status: approved by C

## Why
C doesn't want to pay for a separate API account. They have a Claude plan and Claude Code on their Windows laptop. Every Claude feature should be able to run through Claude Code (billed to the plan), with the API key kept as a fallback. Because plan usage is limited, scoring must be frugal.

## Goals
- All Claude features (fit scoring, resume feedback, cover letters, library drafts, question matching/classification, drafted answers) run through `claude -p` when available.
- Setting **Claude connection**: Auto (default) / Claude Code / API key. Auto = Claude Code if `claude` is on PATH, else API key.
- **Test connection** button on Profile that reports which connection is active and whether it works (one tiny call).
- Frugal scoring:
  1. Free local pre-score of every job against skills from the resume + experience library (no Claude); stored as `pre_score`, shown when there's no fit score.
  2. Only the top `score_cap` (default 50) by pre-score go to Claude.
  3. Claude scores **10 jobs per call**.
  4. Claude sees only the requirements part of each description (trimmed to ~1,500 chars) and a short resume summary made once per resume and reused.
  5. Scoring model setting default **Sonnet**; feedback/cover-letter model setting default **Opus**.

## Non-goals
- A Claude Code skill or a separate script (C chose the in-app approach).
- Installing or signing in Claude Code for C.

## Anti-goals
- `claude -p` must not be able to read or change C's files or run commands: run from an empty temp folder with `--tools ""`, `--disable-slash-commands`, `--strict-mcp-config`, `--setting-sources ""`... (whatever subset is valid), `--no-session-persistence`, and a replaced system prompt.
- No silent failure: a missing `claude`, a signed-out Claude Code, or a usage-limit hit shows a plain message in the dashboard.

## Approaches considered
| | Approach | Trade-off |
|---|---|---|
| **A (chosen)** | Shell out to `claude -p --output-format json --json-schema` per request | Uses C's existing sign-in; one process per call (a few seconds of startup), so batching matters. |
| B | Claude Agent SDK (Python) with the CLI's login | Extra dependency; same CLI underneath; subscription-login use from third-party code is less clearly supported. |
| C | A Claude Code skill C runs in chat | Scoring leaves the dashboard; C chose in-app. |

## Decided by C
- Use Claude Code via the plan; keep API key fallback.
- Frugal scoring: free pre-score → top 50 → batches of 10 → trimmed input + resume summary → Sonnet for scoring, Opus for feedback; both switchable.

## Left to the builder
- Pre-score formula, requirements-section heuristics, exact CLI flag set (verify against docs), error wording.
