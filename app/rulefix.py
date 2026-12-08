"""Fix with Claude: C says what's wrong with one learned rule on the Profile page; Claude rewrites it as the same
kind of rule; it is checked like the app's own rules and saved in its place, marked with C's note.

kind -> key fields: page (host, fingerprint), question (host, question), reading (norm_raw), match (norm_text),
choice (norm_answer, options_sig, strict), fieldfix (host, label_norm, field_type).
A fixed rule is still checked when it next comes up: page steps that fail are forgotten, a field fix that doesn't
work is forgotten, a choice not in the form's list isn't used.
"""
import json

from . import answers, db, fieldfix, filler
from .ai_models import ChoiceFix, FieldFix, PageSteps, QuestionMatchFix, QuestionRuleFix, ReadingFix

KINDS = ("page", "question", "reading", "match", "choice", "fieldfix")
KEYS = {"page": ("host", "fingerprint"), "question": ("host", "question"), "reading": ("norm_raw",),
        "match": ("norm_text",), "choice": ("norm_answer", "options_sig", "strict"),
        "fieldfix": ("host", "label_norm", "field_type")}


class CantFix(ValueError):
    """Nothing was changed: the rule is gone, or Claude's rewrite isn't safe or doesn't fit."""


def _one(sql, args):
    with db.db() as c:
        r = c.execute(sql, args).fetchone()
    if r is None:
        raise CantFix("That rule is gone (it may have been forgotten or learned again). Reload the Profile page.")
    return dict(r)


def _note(note: str) -> str:
    return " ".join((note or "").split())[:300]


# ---- each kind: (rule text, context, model) for Claude, then check and save ----
def _page(key, note, ask):
    r = _one("SELECT * FROM page_patterns WHERE host=? AND fingerprint=?", (key["host"], key["fingerprint"]))
    p = db._pattern(r)
    now = (f"Site: {p['host']}\nPage: {p['note']}\nWhat the app does there: "
           + (json.dumps(p["steps"]) if p["action"] == "steps" else
              f"{p['action']}" + (f" “{p['button']}”" if p.get("button") else "")
              + (f" after typing Profile details {[f[1] for f in p['fills']]}" if p["fills"] else "")))
    ctx = ("Steps: click (a button's text), type (into a box's label: value, or profile_key for a Profile detail), "
           "tick (a checkbox's label), choose (a question's label and the choice), upload_resume. Profile details: "
           + ", ".join(k for k, _ in db.PROFILE_FIELDS))
    out = ask(PageSteps, now, note, ctx)
    keys = {k for k, _ in db.PROFILE_FIELDS}
    steps = []
    for st in out.steps:
        target = (st.target or "").strip()
        if st.do == "click" and filler.is_final_text(target):
            raise CantFix(f"Won't save a step that presses “{target}”: only you submit applications (Submit).")
        if st.do == "type" and "password" in target.lower():
            raise CantFix("Won't save a step that types into a password box.")
        if st.profile_key and st.profile_key not in keys:
            raise CantFix(f"Claude used a Profile detail that doesn't exist ({st.profile_key}).")
        if st.do in ("click", "tick", "choose", "type") and not target:
            raise CantFix("Claude gave a step without a button or box to act on.")
        steps.append({"do": st.do, "target": target, "value": None if st.profile_key else st.value,
                      "profile_key": st.profile_key})
    if not steps:
        raise CantFix("Claude gave no steps. Use Forget to drop this rule instead.")
    db.save_page_pattern(p["host"], p["fingerprint"], p.get("kind") or "told", "steps", None,
                         (out.note or p["note"] or "")[:300], steps=steps, source="told")
    with db.db() as c:
        c.execute("UPDATE page_patterns SET fixed=? WHERE host=? AND fingerprint=?",
                  (_note(note), p["host"], p["fingerprint"]))
    return f"Fixed: on that page of {p['host']} the app now {out.note or 'does the new steps'}."


def _question(key, note, ask):
    r = _one("SELECT * FROM question_rules WHERE host=? AND question=?", (key["host"], key["question"]))
    out = ask(QuestionRuleFix, f"Site: {r['host']}\nQuestion the scan missed: {r['question']}\n"
              f"Required: {'yes' if r['required'] else 'no'}", note, "")
    q = " ".join((out.question or "").split())
    if not q:
        raise CantFix("Claude gave no wording. Use Forget to drop this rule instead.")
    with db.db() as c:
        c.execute("DELETE FROM question_rules WHERE host=? AND question=?", (r["host"], r["question"]))
    db.save_question_rule(r["host"], q, out.required)
    with db.db() as c:
        c.execute("UPDATE question_rules SET fixed=? WHERE host=? AND question=?", (_note(note), r["host"], q))
    return f"Fixed: on {r['host']} the app now looks for “{q}”{' (required)' if out.required else ''}."


def _reading(key, note, ask):
    r = _one("SELECT * FROM question_aliases WHERE norm_raw=?", (key["norm_raw"],))
    now = (f"Field label: {r['norm_raw']}\nRead as: "
           + ("not a question (skipped)" if r.get("is_question") == 0 else f"{r['plain']} (answer type "
              f"{r.get('answer_type') or 'unknown'})"))
    out = ask(ReadingFix, now, note, "")
    plain = " ".join((out.question or "").split()) or r["plain"]
    if out.is_question and not plain:
        raise CantFix("Claude gave no question. Use Forget to drop this rule instead.")
    with db.db() as c:
        c.execute("UPDATE question_aliases SET plain=?, is_question=?, answer_type=?, fixed=?, updated_at=? "
                  "WHERE norm_raw=?", (plain, int(out.is_question), out.answer_type, _note(note), db.now(),
                                      r["norm_raw"]))
    return (f"Fixed: “{r['norm_raw']}” is now " + (f"read as “{plain}”." if out.is_question else "skipped (not a question)."))


def _match(key, note, ask):
    r = _one("SELECT * FROM question_matches WHERE norm_text=?", (key["norm_text"],))
    with db.db() as c:
        saved = [dict(x) for x in c.execute("SELECT id, text FROM questions ORDER BY id")]
        cur = c.execute("SELECT text FROM questions WHERE id=?", (r["question_id"],)).fetchone() \
            if r["question_id"] is not None else None
    now = f"Wording on a form: {r['text'] or r['norm_text']}\nSame as: {cur['text'] if cur else 'none of the saved questions'}"
    ctx = "Saved questions (id: text):\n" + ("\n".join(f"{q['id']}: {q['text']}" for q in saved) or "(none)")
    out = ask(QuestionMatchFix, now, note, ctx)
    if out.question_id is not None and out.question_id not in {q["id"] for q in saved}:
        raise CantFix("Claude picked a saved question that doesn't exist. Nothing changed.")
    with db.db() as c:
        cands = c.execute("SELECT COUNT(*) FROM questions WHERE kind=?", (r["kind"],)).fetchone()[0]
        c.execute("UPDATE question_matches SET question_id=?, cands=?, fixed=? WHERE norm_text=?",
                  (out.question_id, cands, _note(note), r["norm_text"]))
    same = next((q["text"] for q in saved if q["id"] == out.question_id), None)
    return f"Fixed: “{r['text'] or r['norm_text']}” " + (f"now uses your answer to “{same}”." if same else
                                                          "now matches none of your saved questions.")


def _choice(key, note, ask):
    r = _one("SELECT * FROM choice_matches WHERE norm_answer=? AND options_sig=? AND strict=?",
             (key["norm_answer"], key["options_sig"], int(key["strict"])))
    opts = json.loads(r.get("options") or "[]")
    now = f"Question: {r['question'] or '(unknown)'}\nC's answer: {r['norm_answer']}\nChoice picked: {r['choice'] or 'none fits'}"
    ctx = ("The form's choices:\n" + "\n".join(f"- {o}" for o in opts)) if opts else \
        "The form's full list of choices wasn't kept; give the choice exactly as the form words it."
    out = ask(ChoiceFix, now, note, ctx)
    choice = (out.choice or "").strip() or None
    if choice is not None and opts and choice not in opts:
        raise CantFix(f"“{choice}” isn't one of that question's choices. Nothing changed.")
    with db.db() as c:
        c.execute("UPDATE choice_matches SET choice=?, fixed=? WHERE norm_answer=? AND options_sig=? AND strict=?",
                  (choice, _note(note), r["norm_answer"], r["options_sig"], r["strict"]))
    return f"Fixed: “{r['norm_answer']}” now picks " + (f"“{choice}”." if choice else "nothing (you pick).")


def _fieldfix(key, note, ask):
    r = _one("SELECT * FROM field_fixes WHERE host=? AND label_norm=? AND field_type=?",
             (key["host"], key["label_norm"], key["field_type"]))
    out = ask(FieldFix, f"Site: {r['host']}\nField: {r['label_norm']} [{r['field_type']}]\nFix it uses: {r['fix']}",
              note, "")
    if out.fix == "none":
        fieldfix.forget_fix(r["host"], r["label_norm"], r["field_type"])
        return f"Fixed: “{r['label_norm']}” on {r['host']} is filled the normal way again (no special fix)."
    fix = {"fix": out.fix, "pattern": out.pattern or "", "text": out.text or ""}
    with db.db() as c:
        c.execute("UPDATE field_fixes SET fix=?, fixed=? WHERE host=? AND label_norm=? AND field_type=?",
                  (json.dumps(fix), _note(note), r["host"], r["label_norm"], r["field_type"]))
    return f"Fixed: “{r['label_norm']}” on {r['host']} now uses “{out.fix.replace('_', ' ')}”."


_DO = {"page": _page, "question": _question, "reading": _reading, "match": _match, "choice": _choice,
       "fieldfix": _fieldfix}


def fix_rule(kind: str, key: dict, note: str, ask) -> str:
    """Rewrite one learned rule as C's note asks. ask(model, rule_text, note, context) -> model instance (Claude,
    ai.fix_rule). Returns what the rule does now; raises CantFix when nothing changed."""
    if kind not in _DO:
        raise CantFix("That kind of rule can't be fixed; use Forget.")
    note = (note or "").strip()
    if not note:
        raise CantFix("Write what's wrong with the rule first.")
    return _DO[kind]({k: key.get(k, "") for k in KEYS[kind]}, note, ask)
