# Human-style filling Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On every form page, after the rules have filled what they cover, Claude reads a map of the whole page in one call and fills every remaining question (guesses flagged on Review), reads follow-up questions after filling, and turns its disagreements with Claude-made rules into narrower or replaced rules.

**Architecture:** A new `app/pagemap.py` tags every usable control in the form and builds a text outline. A new `app/readpage.py` holds the pure logic: annotating rule decisions, checking Claude's items, and merging them into the `FillPlan`. `ai.read_page` is the Claude call. `rules.py` gains rule exceptions and in-place replacements. `Runner._plan` calls the read (instead of the missed-questions check) when the session has `page_map`; `_prefill` runs follow-up rounds.

**Tech Stack:** Python 3, Playwright (sync), FastAPI + Jinja2, SQLite, pydantic models with `ai._call`, pytest.

**Spec:** `docs/superpowers/specs/2026-12-08-human-style-filling-design.md`

## Global Constraints

- Never press Submit / Apply / Send / Finish / Complete; `press` only targets an option button inside a question (reuse `filler.is_final_text`).
- Never type into a password box. Never send what is typed in text boxes to Claude: text-like controls report only `filled` / `empty`.
- Contact Profile keys go to Claude as keys only: `first_name, last_name, email, phone, location, linkedin, github, website`. Other Profile keys (`school, degree, major, grad_date, gpa`) go with values.
- Claude off / `AIStop` / any error in the read: the plan is exactly what today's rule layer produced (no read, no flags from it).
- Outline cap: 30,000 characters (`pagemap.OUTLINE_MAX`). A cut outline makes the page not auto-continue.
- Follow-up rounds: at most 3 per page (`readpage.MAX_ROUNDS`).
- `read_page` uses `ai.writing_model()`.
- Claude may only override rule kinds `profile_map`, `question_match`, `choice_match`, `reading`. C-owned values (Profile values, saved answers, told steps) are never changed automatically.
- Trace events `page.read` and `page.followup` hold counts and labels, never values.

## Review Focus

1. **Claude returns a control id from a previous map after the page re-rendered** → item refused, shown on the red card, nothing typed elsewhere. Test in Task 4 (`test_unknown_control_refused`).
2. **Claude answers a question the rule layer already planned, with a different value but no `disagree`** → the rule's value wins; Claude's value is ignored. Test in Task 4 (`test_rule_wins_without_disagree`).
3. **The map tags an element the scanner also found, and Claude puts a guess on it** → no duplicate `PlanQuestion`; the existing question gets the guess. Test in Task 4 (`test_guess_on_scanned_question_no_duplicate`).
4. **A follow-up round reveals a control that again reveals another one, forever** → stops after 3 rounds; the page waits for C. Test in Task 6 (`test_followups_stop_after_three_rounds`).
5. **A site-filled box (Workday resume parse) gets a `type` item** → refused, never typed over. Test in Task 4 (`test_filled_box_not_overwritten`).

---

### Task 1: Page map

**Files:**
- Create: `app/pagemap.py`
- Create: `tests/fixtures/forms/human.html`
- Modify: `app/filler.py` (BrowserSession: add `page_map`)
- Test: `tests/test_pagemap.py`

**Interfaces:**
- Produces:
  - `@dataclass MapControl(id: str, kind: str, label: str, options: list[str], required: bool, state: str, filled: bool)`. `kind` in `text | textarea | select | radio_group | checkbox | checkbox_group | combobox | listbox | buttons | date | number | editable | file`. `state`: chosen option text for choice kinds, else `""`.
  - `@dataclass PageMap(lines: list[str], controls: dict[str, MapControl], sig: str, cut: bool)` with `outline(notes: dict[str, str] | None = None) -> str`: one line per text block or control, a control line `[cN] <kind> "<label>" choices: a | b (state) [required] <note>`. Capped at `OUTLINE_MAX`.
  - `page_map(page) -> PageMap`: runs `MAP_JS` on the form root (`ROOT_JS` dialog, else the `<form>` with most controls, else `body`), tags `data-aja-id`. Ids stay stable across calls for elements already tagged (reuse existing attribute, continue numbering).
  - `link_fields(page, fields: list[Field]) -> dict[str, str]`: field selector → control id of the element it resolves to (for radio: the group's first input; checkbox_group / buttons: the box element).
  - `field_for(c: MapControl) -> Field`: `selector=f'[data-aja-id="{c.id}"]'`, field_type mapping `radio_group→radio` (selector then `[data-aja-id="cN"] input[type=radio], [data-aja-id="cN"][role=radio]`, see step 3), `editable→textarea`, `number→text`, others same name; `labelled=True`, `required`, `options`, `value=c.state`.
  - `BrowserSession.page_map(job_id) -> tuple[PageMap, dict[str, str]]` (map plus `link_fields` for the slot's last scanned fields passed in): signature `page_map(self, job_id: int, fields: list) -> tuple[PageMap, dict]`.

- [ ] **Step 1: Write the fixture** `human.html`: a native text input "Full name" (value `SECRETVALUE`), a `<select>` "Pronouns", a password input, a div-based ARIA radio group (`role=radiogroup`, two `div[role=radio]` "Yes"/"No") titled by a sibling `<p>` "Will you need sponsorship?" with no fieldset (the scanner misses this), a `div[contenteditable=true]` after "Anything else we should know?", two `button[aria-pressed]` "Yes"/"No" under "Open to relocation?", a hidden react-select helper input (`aria-hidden=true tabindex=-1 opacity 0`), and a "Submit application" button.

- [ ] **Step 2: Write failing browser tests** (pattern: `session` fixture from `tests/test_missed_questions.py`)

```python
def test_map_finds_controls_the_scanner_misses(session):
    session.open_job({"id": 1, "url": (FORMS / "human.html").as_uri(), "apply_url": None, "apply_mode": "auto"})
    pm, _ = session.page_map(1, [])
    kinds = {c.label: c.kind for c in pm.controls.values()}
    assert kinds["Will you need sponsorship?"] == "radio_group"
    assert kinds["Anything else we should know?"] == "editable"
    assert kinds["Open to relocation?"] == "buttons"
    assert "password" not in {c.kind for c in pm.controls.values()}
    assert len(pm.controls) == 5  # helper input and Submit button not listed

def test_outline_never_holds_typed_text(session):
    ...; out = pm.outline()
    assert "SECRETVALUE" not in out and "filled" in out and "Will you need sponsorship?" in out

def test_ids_stable_across_calls(session):
    a, _ = session.page_map(1, []); b, _ = session.page_map(1, [])
    assert a.controls.keys() == b.controls.keys() and a.sig == b.sig

def test_scanned_fields_link_to_controls(session):
    fields = session.rescan(1)
    _, links = session.page_map(1, fields)
    name = next(f for f in fields if f.label == "Full name")
    assert links[name.selector] in _ids_with_label(session, 1, "Full name")

def test_outline_cut_marks_map(): # pure: PageMap with 40k chars of lines
    pm = PageMap(lines=["x" * 1000] * 40, controls={}, sig="s", cut=False)
    assert len(pm.outline()) <= pagemap.OUTLINE_MAX
```

- [ ] **Step 3: Run** `pytest tests/test_pagemap.py -v` → FAIL (module missing).

- [ ] **Step 4: Implement `app/pagemap.py`** and `BrowserSession.page_map`. `MAP_JS` reuses the visibility / helper / required tests from `SCAN_JS` (copy the small helpers; don't refactor `SCAN_JS`). Labels: own label (`label[for]`, wrapping label, aria-label, aria-labelledby), else the nearest preceding text block (like `near` in `SCAN_JS`). Radio groups: native radios grouped by `name`, ARIA radios grouped by their `[role=radiogroup]` (tag the group element). `sig` = sha1 of host + lines + per-control `(kind,label,options)`, lowercased, digits removed; states excluded. `page_map` sets `cut=True` when the outline was truncated. Add a `radio_group` filling path: `filler._set` for `field_type == "radio"` already iterates `page.query_selector_all(f.selector)`; for ARIA radios add a branch in `pagemap.field_for` producing `field_type="buttons"` with the group as box, so `_press_choice` clicks by text (check `_press_choice` handles `role=radio` children; extend its selector to `[role=radio]` if not).

- [ ] **Step 5: Run** `pytest tests/test_pagemap.py -v` → PASS.

- [ ] **Step 6: Commit** `feat: page map of every control a person could use`

### Task 2: Claude reads the page

**Files:**
- Modify: `app/ai_models.py`, `app/ai.py`
- Test: `tests/test_read_page_ai.py`

**Interfaces:**
- Produces:
  - `ReadItem(BaseModel)`: `question: str`, `controls: list[str]`, `do: Literal["type","choose","tick","press","skip"]`, `value: str | None = None`, `profile_key: str | None = None`, `source: Literal["rule","profile","saved","resume","guess","essay"]`, `required: bool = False`, `note: str = ""`.
  - `Disagree(BaseModel)`: `control: str`, `about: Literal["match","value"]`, `better: str` (value, profile key, choice or plain question wording), `better_kind: Literal["value","profile_key","skip","reading"]`, `scope: Literal["this_question_on_site","this_question_everywhere"]`, `reason: str`.
  - `PageRead(BaseModel)`: `items: list[ReadItem]`, `disagree: list[Disagree]`.
  - `ai.read_page(outline: str, profile: dict, saved: list[tuple[str, str]], resume: str, job: dict, client=None) -> PageRead`. `ai.CONTACT_KEYS = ("first_name","last_name","email","phone","location","linkedin","github","website")`.

- [ ] **Step 1: Write failing tests** with `FakeClient(default=PageRead(items=[], disagree=[]))`:

```python
def test_read_page_sends_outline_and_safe_profile(tmp_db):
    fake = FakeClient(default=PageRead(items=[], disagree=[]))
    ai.read_page("[c1] text \"Full name\" filled", {"email": "me@x.edu", "gpa": "3.8", "school": "SBU"},
                 [("Are you 18?", "Yes")], "resume summary", {"title": "SWE", "company": "Acme", "description": "Python"},
                 client=fake)
    sent = fake.calls[0]["messages"][0]["content"]
    assert "[c1]" in sent and "gpa: 3.8" in sent and "school: SBU" in sent
    assert "me@x.edu" not in sent and "email" in sent          # key only
    assert "Are you 18? -> Yes" in sent and "Acme" in sent
    assert fake.calls[0]["model"] == ai.writing_model()

def test_instructions_forbid_submit_and_require_sources(tmp_db):
    assert "Submit" in ai.READ_INSTRUCTIONS and "guess" in ai.READ_INSTRUCTIONS and "disagree" in ai.READ_INSTRUCTIONS
```

- [ ] **Step 2: Run** `pytest tests/test_read_page_ai.py -v` → FAIL.

- [ ] **Step 3: Implement** models and `read_page` via `ai._call(PageRead, READ_INSTRUCTIONS, user, max_tokens=16000, model=writing_model())`. `READ_INSTRUCTIONS` says: fill the page as the candidate would; one item per question, using the control ids shown; lines annotated `rule:` are already handled (return `source=rule` and the same value unless you disagree, then add a `disagree`, `about=match` when the rule picked the wrong saved answer / choice / Profile detail / reading, `about=value` when the answer itself seems wrong); use Profile keys for contact details; `saved`/`profile` only when that answer clearly applies; `resume` when the answer comes from the resume; `guess` with a one-line `note` otherwise; `essay` for open writing questions (leave value empty); `skip` for things that aren't questions; never press Submit/Apply/Send/Finish; never touch controls marked filled unless annotated by a rule. Include `ai.requirements_excerpt(job["description"])`.

- [ ] **Step 4: Run** → PASS. **Step 5: Commit** `feat: Claude reads the whole page map and says what goes in each control`

### Task 3: Rule exceptions and in-place replacements

**Files:**
- Modify: `app/db.py` (schema), `app/rules.py`
- Test: `tests/test_rule_exceptions.py`

**Interfaces:**
- Produces (in `rules.py`):
  - table `rule_exceptions(host, question_norm, rule_kind, better, better_kind, reason, uses INTEGER DEFAULT 0, created_at, PRIMARY KEY(host, question_norm, rule_kind))`; table `read_pages(host, sig, created_at, PRIMARY KEY(host, sig))`.
  - `save_exception(host: str, question: str, rule_kind: str, better: str, better_kind: str, reason: str) -> None`
  - `exception_for(host: str, question: str) -> dict | None` (matches `answers.normalize(question)`; bumps `uses`)
  - `forget_exception(host: str, question_norm: str, rule_kind: str) -> None`; `exceptions() -> list[dict]`
  - `replace_rule(rule_kind: str, key: str, better: str, better_kind: str) -> bool`: `choice_match` key `"norm_answer|options_sig|strict"` → update `choice`; `question_match` key `norm_text` → set `question_id` to the saved question whose text normalizes to `better` (False if none); `reading` key `norm_raw` → `plain=better` (or `is_question=0` when `better_kind=="skip"`); `profile_map` → False (can't replace; caller saves a site exception). If PR 51 (`app/rulefix.py`, `rulefix.fix_rule(kind, key, note, ask)`) is merged by then, implement `replace_rule` by calling `rulefix.fix_rule` with an `ask` that returns the already-decided answer (no second Claude call), mapping kinds `choice_match→choice`, `question_match→match`, `reading→reading`, and treating `rulefix.CantFix` as False.
  - `read_page_known(host: str, sig: str) -> bool`; `mark_read(host: str, sig: str) -> None`.

- [ ] **Step 1: Write failing tests**: save → `exception_for` returns it (other host: None; other wording: None); `forget_exception` removes it; `replace_rule("choice_match", ...)` changes the stored choice and `saved_pick` returns the new one; `replace_rule("question_match", ...)` re-points the match and `answers.lookup` returns the new question's answer; `replace_rule("reading", key, "", "skip")` makes `answers.read_field` return `is_question=False`; `replace_rule("profile_map", ...)` is False; `mark_read`/`read_page_known` round-trip.
- [ ] **Step 2: Run** `pytest tests/test_rule_exceptions.py -v` → FAIL.
- [ ] **Step 3: Implement.** Schema via the same `CREATE TABLE IF NOT EXISTS` block in `db.py`.
- [ ] **Step 4: Run** → PASS. **Step 5: Commit** `feat: rule exceptions per site and question, and in-place replacement of Claude-made rules`

### Task 4: Merge Claude's read into the plan (pure)

**Files:**
- Create: `app/readpage.py`
- Modify: `app/filler.py` (`PlanQuestion`: add `rule: RuleRef | None = None`, `guess_note: str = ""`, `claude_note: str = ""`, `changed_rule: str = ""`, `from_read: bool = False`)
- Test: `tests/test_readpage.py`

**Interfaces:**
- Consumes: `PageMap`, `MapControl`, `field_for` (Task 1); `PageRead`, `ReadItem`, `Disagree` (Task 2); `rules.save_exception`, `rules.replace_rule` (Task 3).
- Produces:
  - `@dataclass RuleRef(kind: str, key: str, owner: Literal["you","claude"])`; kinds `profile` (owner you), `profile_map` (claude), `saved_answer` (you), `question_match` (claude), `choice_match` (claude), `reading` (claude), `exception` (claude).
  - `rule_refs(plan: FillPlan) -> dict[str, RuleRef]` (selector → ref, from `known_fields` (profile/profile_map), `PlanQuestion.lookup` (saved_answer; `question_match` when the lookup came via `question_matches`; `choice_match` when `fitted_from`), `q.ask` (reading)). Store the ref on `PlanQuestion.rule` during `_plan` so it's known; `rule_refs` reads it.
  - `notes_for(plan, links: dict[str,str]) -> dict[str, str]`: control id → `rule: <owner words> "<value>"`, for `PageMap.outline(notes)`.
  - `@dataclass Merge(new: list[PlanQuestion], refused: list[str], changes: list[str], notes: int, guesses: int)`
  - `merge(plan: FillPlan, read: PageRead, pm: PageMap, links: dict[str,str], profile: dict, host: str) -> Merge`: mutates `plan` in place.
  - `MAX_ROUNDS = 3`

Merge rules (the algorithm the tests pin):
1. Item checks, refusing to `refused` (question text) when: any control id not in `pm.controls`; `press` whose value matches `filler.is_final_text`; target control `filled` and no rule covers it (Review Focus 5); `profile_key` empty in profile; `choose` value not in the control's options when it has options.
2. Item on a control linked to a planned question / known field: `source=rule` or same value → nothing. Different value without a `disagree` → nothing (rule wins). Unanswered planned question (no lookup answer) → set `lookup.answer`; `guess`/`resume` → `guess_note`, `auto=False`; `profile`/`saved` → `auto=True` (design call 2).
3. Item on an unlinked control → new `PlanQuestion(field_for(control), Lookup(None, kind, answer, auto), from_read=True)` with the same trust rules; `essay` → `kind="writing"`, answer empty, marked for drafting by the runner; `skip` → `not_question=True`.
4. `disagree` on a linked control: ref owner `you` or `about=="value"` → `q.claude_note = f"Claude thinks: {better} — {reason}"`, value unchanged. Owner `claude` and `about=="match"`: `scope=="this_question_everywhere"` and `replace_rule(...)` True → apply `better`; else `save_exception(host, q.text, ref.kind, better, better_kind, reason)` and apply. Either way `q.changed_rule = reason`, `auto=False`, append to `changes`.

- [ ] **Step 1: Write failing tests** (pure, build `FillPlan`/`PageMap` by hand):
  `test_new_control_becomes_question`, `test_guess_marked_and_not_auto`, `test_profile_item_trusted`, `test_resume_item_is_guess`, `test_unknown_control_refused`, `test_submit_press_refused`, `test_filled_box_not_overwritten`, `test_rule_wins_without_disagree`, `test_guess_on_scanned_question_no_duplicate`, `test_disagree_with_your_answer_is_note_only` (saved answer unchanged, nothing in `rules.exceptions()`), `test_disagree_with_choice_match_on_site_saves_exception`, `test_disagree_everywhere_replaces_rule`, `test_profile_map_disagree_becomes_exception`, `test_essay_item_is_writing_question`, `test_notes_for_annotates_rules`.
- [ ] **Step 2: Run** `pytest tests/test_readpage.py -v` → FAIL.
- [ ] **Step 3: Implement** `app/readpage.py` and the `PlanQuestion` fields.
- [ ] **Step 4: Run** → PASS. **Step 5: Commit** `feat: merge Claude's page read into the plan, rules first`

### Task 5: The run reads each page

**Files:**
- Modify: `app/runner.py` (`_plan`, new `_read_page`, `_can_continue`, `Slot`, `check_missed`, `_lookup_one` for exceptions), `app/trace.py` if a helper is needed
- Test: `tests/test_read_page_run.py`

**Interfaces:**
- Consumes: Tasks 1–4. Module attribute `runner.read_page = ai.read_page` (tests replace it, like `missed_questions`).
- Produces: `Slot.read: object = None` (last `Merge`), `Slot.read_cut: bool = False`; `Run._read_page(slot, fields, force=False) -> Merge | None`.

Behavior:
- In `_plan`, when `self._checks_missed()` and the session has `page_map`: the per-field lookups run as today; when the counter reaches zero, instead of queuing prefill directly, run `_read_page` (in the pool) then queue prefill. Without `page_map`, today's `_check_missed` path is unchanged (keeps existing tests valid).
- Before lookups, apply site exceptions: for each question and known field, `rules.exception_for(host, q.text)` → replace answer per `better_kind` (value / profile_key value / skip → `not_question`); mark `q.rule = RuleRef("exception", ...)`, `auto=True`.
- `_read_page`: `pm, links = session.page_map(job_id, fields)`; skip when `not force and not pm.cut and rules.read_page_known(host, pm.sig)` and every question is answered by a rule. Else build notes, call `read_page(pm.outline(notes), profile, saved_short_answers, resume_summary, job)`, `merge`, set `slot.missed` to `MissedQuestion(question=t, required=False)` for each refused, `slot.read = merge`. Mark read when `merge.guesses == 0 and not merge.changes and not merge.refused and merge.notes == 0`. Essay items: call `ai.draft_answer(question, job, resume_text, db.active_experiences())`, set answer, `auto=False`, add selector to a `slot.drafted` set used by the existing outline highlight. `AIStop` → `_stop_ai`; any exception → no read, no flags. Trace `page.read` with counts.
- `saved_short_answers` = `[(r["text"], r["answer"]) for r in answers.list_short() if r["answer"]]`; resume summary via `ai.resume_summary(db.get_resume())` (`get_resume()` with no id is the default resume; skip when None).
- `_can_continue` also false when any question has `guess_note`, `claude_note` or `changed_rule`, or `slot.read_cut`.
- An exception that fails is forgotten: in `save_review`, when C changes the answer of a question whose `rule.kind == "exception"`, or the field lands in `slot.problems` after prefill, call `rules.forget_exception`. Tests: `test_exception_forgotten_when_you_change_it`, `test_exception_forgotten_when_field_fails`.
- `check_missed(job_id)` ("Check this page again") calls `_read_page(..., force=True)` when available.

- [ ] **Step 1: Write failing tests** with a `Mapped(FakeSession)` that returns a fixed `PageMap` and links, and `monkeypatch.setattr(runner, "read_page", fake)`:
  `test_unscanned_question_is_filled_from_read` (prefill values include the new control's selector), `test_guess_blocks_auto_continue`, `test_claude_off_plan_unchanged` (fake asserts not called; plan equals the no-read plan), `test_usage_limit_sets_notice`, `test_error_means_no_read`, `test_known_page_not_read_again` (second job same sig → no call), `test_new_question_changes_sig_and_reads`, `test_site_exception_applied_without_claude`, `test_refused_item_on_red_card`, `test_session_without_page_map_uses_old_check`.
- [ ] **Step 2: Run** `pytest tests/test_read_page_run.py -v` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS; also `pytest tests/test_missed_questions.py tests/test_runner.py tests/test_auto_continue.py -q` → PASS.
- [ ] **Step 5: Commit** `feat: each form page is read by Claude after the rules, and what it finds is filled`

### Task 6: Follow-up questions after filling

**Files:**
- Modify: `app/runner.py` (`_prefill`), `app/filler.py` (`BrowserSession.fill_more`)
- Test: `tests/test_read_page_run.py`

**Interfaces:**
- Produces: `BrowserSession.fill_more(job_id: int, plan: FillPlan, values: dict) -> list[str]` (calls `fill(page, plan, values)` with no uploads; returns problems).

Behavior: after a successful prefill (and before `_can_continue`), when reads are on: up to `MAX_ROUNDS` times, `pm2, links2 = session.page_map(job_id, slot.fields)`; new ids = ids not in the previous map; none → stop. Else read again with the new controls' notes `new`, merge, `fill_more` the new questions' values (`filler.prefill_values` restricted to new selectors), add problems. If the 3rd round still found new controls, set `slot.read_cut = True`. Trace `page.followup` with round and count.

- [ ] **Step 1: Write failing tests**: `test_followup_question_filled` (the fake map gains a control after `prefill_job`; second read fills it via `fill_more`), `test_followups_stop_after_three_rounds` (map grows every call → exactly 3 follow-up reads, page `ready`, `_can_continue` False), `test_no_followup_when_map_unchanged`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: questions that appear after filling are read and filled too`

### Task 7: Review and Profile

**Files:**
- Modify: `app/templates/_questions.html`, `app/templates/profile.html`, `app/main.py`
- Test: `tests/test_web.py` (or `tests/test_read_page_web.py`)

Behavior:
- Review question block: `guess_note` → badge `Claude's guess` and the note; `claude_note` → line plus button "Use Claude's answer" (fills the answer box with Claude's value via a small inline script; saving goes through normal answer memory); `changed_rule` → line `Claude changed a rule: <reason>`; `from_read` questions the scanner missed show a small `found by Claude` tag.
- Profile "What the app has learned": a "Rule exceptions" list (site, question, what it overrides, reason, uses) with Forget posting to `POST /learned/exceptions/forget` (host, question_norm, rule_kind) → `rules.forget_exception`.

- [ ] **Step 1: Write failing tests**: review page HTML contains "Claude's guess" and the note for a guessed question; contains "Use Claude's answer" for a note; profile lists a saved exception; forget route removes it.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: Review shows Claude's guesses and rule changes; Profile lists rule exceptions`

### Task 8: Full suite and docs

- [ ] **Step 1:** `pytest -q` → all pass (browser tests included).
- [ ] **Step 2:** README: one paragraph on how pages are filled now (rules first, Claude reads the rest, guesses wait for you).
- [ ] **Step 3: Commit** `docs: how pages are filled`
