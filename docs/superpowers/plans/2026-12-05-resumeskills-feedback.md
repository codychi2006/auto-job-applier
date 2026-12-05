# ResumeSkills for Resume Feedback Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Resume feedback (general and per-job) and cover letters follow the vendored ResumeSkills playbooks, with the app's honesty rule overriding them.

**Architecture:** Verbatim `SKILL.md` copies live in `app/resumeskills/`; `guidance(names)` wraps them in a preamble. `ai._call` sends that text as its own cached system block between the instructions and the resume.

**Tech Stack:** Python 3, pydantic, pytest. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-05-resumeskills-feedback-design.md`

## Global Constraints
- Upstream: https://github.com/Paramchoudhary/ResumeSkills, commit `74ae19e7c62b0516d1c298328e5544976c12da5d`, MIT; keep `LICENSE` verbatim.
- Skill sets: GENERAL = resume-bullet-writer, resume-quantifier, resume-ats-optimizer; JOB = GENERAL + resume-tailor; COVER = cover-letter-generator.
- HONESTY wins over the skills: no estimated numbers; where a metric would help, say so in the reason.
- Don't touch filler, queue, resume-replace code, output schemas or templates.
- Files must load on Windows: read with `encoding="utf-8"`.

## Review Focus
- A skill file missing from the package (bad install/rename) → `guidance` raises a clear error naming the file, not a silent empty prompt. Test in Task 1.
- Non-feedback calls (scoring, extraction, question drafting) must not pay for the skill text. Test in Task 2.
- The preamble must appear before the skills and HONESTY after them (recency). Test in Task 1.
- Claude Code backend joins system blocks into one file; a guidance block must reach it. Covered: it joins all blocks (existing code) — Test in Task 2 via FakeClient system list.

---

### Task 1: Vendored skills and loader

**Files:**
- Create: `app/resumeskills/__init__.py`, `app/resumeskills/LICENSE`, `app/resumeskills/README.md`, `app/resumeskills/{resume-bullet-writer,resume-quantifier,resume-ats-optimizer,resume-tailor,cover-letter-generator}.md`
- Test: `tests/test_resumeskills.py`

**Interfaces:**
- Produces: `GENERAL: tuple[str,...]`, `JOB: tuple[str,...]`, `COVER: tuple[str,...]`, `guidance(names: Iterable[str]) -> str`, `UPSTREAM: str` (repo URL).

- [ ] Step 1: tests
```python
def test_guidance_has_each_skill_preamble_first_honesty_last():
    g = resumeskills.guidance(resumeskills.JOB)
    for n in resumeskills.JOB: assert f"name: {n}" in g
    assert g.index("Paramchoudhary/ResumeSkills") < g.index("name: resume-bullet-writer")
    assert g.rstrip().endswith(ai.HONESTY)   # import HONESTY from app.ai
    assert "estimat" in g.split("name: ")[0].lower()  # preamble overrides estimation advice
def test_sets(): assert set(GENERAL) < set(JOB) and "resume-tailor" not in GENERAL and COVER == ("cover-letter-generator",)
def test_missing_skill_raises(): with pytest.raises(FileNotFoundError, match="nope"): guidance(["nope"])
def test_license_vendored(): assert "MIT License" in (Path(resumeskills.__file__).parent / "LICENSE").read_text("utf-8")
```
- [ ] Step 2: run `pytest tests/test_resumeskills.py -q` → fails (no module).
- [ ] Step 3: copy files from upstream commit; write README (source, commit, refresh steps); implement `guidance`. To avoid a circular import, `ai.py` passes nothing — `guidance` imports `HONESTY` lazily from `app.ai` inside the function.
- [ ] Step 4: tests pass.
- [ ] Step 5: commit `feat: vendor ResumeSkills playbooks with a guidance loader`.

### Task 2: Send guidance with feedback and cover letters

**Files:**
- Modify: `app/ai.py` (`_call`, `FEEDBACK_INSTRUCTIONS`, `resume_feedback`, `cover_letter`)
- Test: `tests/test_ai.py`

**Interfaces:**
- Consumes: Task 1's `guidance`, `GENERAL`, `JOB`, `COVER`.
- Produces: `_call(..., guidance: str = "")` — when non-empty, a `{"type":"text","text":guidance,"cache_control":{"type":"ephemeral"}}` block at `system[1]`, before the context block.

- [ ] Step 1: tests
```python
def test_job_feedback_sends_job_skills(): system = call resume_feedback(job,...).system; assert "name: resume-tailor" in system[1]["text"] and system[1]["cache_control"]; assert "Current resume" in system[2]["text"]
def test_general_feedback_sends_general_skills(): resume_feedback(None,...); assert "name: resume-quantifier" in system[1]["text"] and "name: resume-tailor" not in it
def test_cover_letter_sends_cover_skill(): assert "name: cover-letter-generator" in system[1]["text"]
def test_other_calls_send_no_skills(): score_fit / draft_answer / extract_library → no system block contains "ResumeSkills"
```
- [ ] Step 2: run them → fail.
- [ ] Step 3: implement; add to `FEEDBACK_INSTRUCTIONS` and cover-letter instructions one sentence: "Apply the ResumeSkills playbooks provided below; when a bullet would be stronger with a metric the resume doesn't give, say so in the reason instead of writing a number."
- [ ] Step 4: full suite `pytest -q` passes.
- [ ] Step 5: commit `feat: resume feedback and cover letters follow ResumeSkills`.
