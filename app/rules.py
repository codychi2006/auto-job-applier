"""Claude's decisions kept as rules, so the same question is never asked of Claude twice.

choice_matches: an answer mapped onto a form's choices ("3.85" -> "3.75 - 4.00"), per exact choice list.
checked_pages: pages Claude already read for missed questions (per site and found field list).
Other rules live beside what they serve: page_patterns and question_rules (db), question_aliases and
question_matches (answers).
"""
import hashlib
import json

from . import db


def _norm(s: str) -> str:
    return " ".join((s or "").split()).lower()


def options_sig(options) -> str:
    keys = sorted({_norm(o) for o in options if o and o.strip()})
    return hashlib.sha1("\n".join(keys).encode()).hexdigest()[:16]


def _row(answer, options, strict):
    with db.db() as c:
        return c.execute("SELECT * FROM choice_matches WHERE norm_answer=? AND options_sig=? AND strict=?",
                         (_norm(answer), options_sig(options), int(bool(strict)))).fetchone()


def saved_pick(question: str, answer: str, options, strict: bool = False) -> str | None:
    """The choice remembered for this answer and this exact choice list, or None. Never asks Claude."""
    opts = [o for o in options if o]
    if not opts or not (answer or "").strip():
        return None
    row = _row(answer, opts, strict)
    return row["choice"] if row and row["choice"] in opts else None


def remembering(picker, on_ask=None):
    """picker(question, answer, options[, strict]) asked once per answer and choice list; its answer, including
    "none fits", is saved and reused. A failure (no credit, network) raises and saves nothing."""
    def pick(question, answer, options, strict: bool = False):
        opts = [o for o in options if o]
        if not opts or not (answer or "").strip():
            return None
        row = _row(answer, opts, strict)
        if row is not None:
            with db.db() as c:
                c.execute("UPDATE choice_matches SET uses = uses + 1 WHERE norm_answer=? AND options_sig=? AND strict=?",
                          (row["norm_answer"], row["options_sig"], row["strict"]))
            return row["choice"] if row["choice"] in opts else None
        if on_ask is not None:
            on_ask()
        got = picker(question, answer, opts, strict=True) if strict else picker(question, answer, opts)
        got = got if got in opts else None
        with db.db() as c:
            c.execute("INSERT OR REPLACE INTO choice_matches (norm_answer, options_sig, strict, choice, question, uses, "
                      "created_at, options) VALUES (?,?,?,?,?,0,?,?)",
                      (_norm(answer), options_sig(opts), int(bool(strict)), got, question, db.now(), json.dumps(opts)))
        return got
    return pick


def choice_matches() -> list[dict]:
    with db.db() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM choice_matches ORDER BY created_at DESC")]
    for r in rows:
        r["options"] = json.loads(r.get("options") or "[]")
    return rows


def forget_choice_match(norm_answer: str, sig: str, strict) -> None:
    with db.db() as c:
        c.execute("DELETE FROM choice_matches WHERE norm_answer=? AND options_sig=? AND strict=?",
                  (norm_answer, sig, int(strict)))


# ---- pages Claude already read for missed questions ----
def page_sig(host: str, found) -> str:
    """found: (label, field type) of each field found on the page. Same site and same questions = same page."""
    keys = sorted({_norm(label) for label, _ in found if (label or "").strip()})
    return hashlib.sha1("\n".join([host or ""] + keys).encode()).hexdigest()[:16]


def page_checked(host: str, sig: str) -> bool:
    with db.db() as c:
        return c.execute("SELECT 1 FROM checked_pages WHERE host=? AND sig=?", (host or "", sig)).fetchone() is not None


def mark_checked(host: str, sig: str) -> None:
    with db.db() as c:
        c.execute("INSERT OR IGNORE INTO checked_pages (host, sig, created_at) VALUES (?,?,?)", (host or "", sig, db.now()))


def checked_pages() -> list[dict]:
    """Per site: how many page layouts Claude has already read for missed questions."""
    with db.db() as c:
        return [dict(r) for r in c.execute("SELECT host, COUNT(*) AS pages, MAX(created_at) AS last FROM checked_pages "
                                           "GROUP BY host ORDER BY host")]


def forget_checked(host: str) -> None:
    with db.db() as c:
        c.execute("DELETE FROM checked_pages WHERE host=?", (host or "",))


# ---- rule exceptions: Claude's narrower rule for one question on one site ----
def save_exception(host: str, question: str, rule_kind: str, better: str, better_kind: str, reason: str) -> None:
    """On this site, for this exact question wording, use better instead of what the rule_kind rule gives."""
    from .answers import normalize
    with db.db() as c:
        c.execute("INSERT OR REPLACE INTO rule_exceptions (host, question_norm, rule_kind, question, better, better_kind, "
                  "reason, uses, created_at) VALUES (?,?,?,?,?,?,?,0,?)",
                  (host or "", normalize(question), rule_kind, question, better or "", better_kind, reason or "", db.now()))


def exception_for(host: str, question: str) -> dict | None:
    from .answers import normalize
    norm = normalize(question)
    with db.db() as c:
        row = c.execute("SELECT * FROM rule_exceptions WHERE host=? AND question_norm=? ORDER BY created_at DESC LIMIT 1",
                        (host or "", norm)).fetchone()
        if row is None:
            return None
        c.execute("UPDATE rule_exceptions SET uses = uses + 1 WHERE host=? AND question_norm=? AND rule_kind=?",
                  (row["host"], row["question_norm"], row["rule_kind"]))
    return dict(row)


def forget_exception(host: str, question_norm: str, rule_kind: str) -> None:
    with db.db() as c:
        c.execute("DELETE FROM rule_exceptions WHERE host=? AND question_norm=? AND rule_kind=?",
                  (host or "", question_norm, rule_kind))


def forget_exceptions_for(host: str, question: str) -> None:
    """Every exception for this question on this site (C changed the answer, or the field didn't take it)."""
    from .answers import normalize
    with db.db() as c:
        c.execute("DELETE FROM rule_exceptions WHERE host=? AND question_norm=?", (host or "", normalize(question)))


def exceptions() -> list[dict]:
    with db.db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM rule_exceptions ORDER BY host, created_at")]


# ---- Claude replaces a rule it made, everywhere (through rulefix, with the answer already decided) ----
def replace_rule(rule_kind: str, key: str, better: str, better_kind: str, reason: str = "") -> bool:
    """rule_kind: choice_match (key "norm_answer|options_sig|strict"), question_match (key norm_text), reading (key
    norm_raw). profile_map can't be replaced (use a site exception). False when nothing changed."""
    from . import answers, rulefix
    from .ai_models import ChoiceFix, QuestionMatchFix, ReadingFix
    note = "Claude, while filling: " + (reason or "a better answer")
    if rule_kind == "choice_match":
        try:
            na, sig, strict = key.rsplit("|", 2)
        except ValueError:
            return False
        kind, k, out = "choice", {"norm_answer": na, "options_sig": sig, "strict": int(strict)}, \
            ChoiceFix(choice=better or None)
    elif rule_kind == "question_match":
        with db.db() as c:
            row = c.execute("SELECT id FROM questions WHERE norm_text=? ORDER BY id LIMIT 1",
                            (answers.normalize(better),)).fetchone()
        if row is None:
            return False
        kind, k, out = "match", {"norm_text": key}, QuestionMatchFix(question_id=row["id"])
    elif rule_kind == "reading":
        with db.db() as c:
            cur = c.execute("SELECT answer_type FROM question_aliases WHERE norm_raw=?", (key,)).fetchone()
        atype = (cur["answer_type"] if cur else "") or "text"
        skip = better_kind == "skip"
        kind, k, out = "reading", {"norm_raw": key}, ReadingFix(is_question=not skip, question="" if skip else better,
                                                                 answer_type=atype)
    else:
        return False
    try:
        rulefix.fix_rule(kind, k, note, lambda *a: out)
    except rulefix.CantFix:
        return False
    return True


# ---- form pages Claude already read in full (page map signature) ----
def read_page_known(host: str, sig: str) -> bool:
    with db.db() as c:
        return c.execute("SELECT 1 FROM read_pages WHERE host=? AND sig=?", (host or "", sig)).fetchone() is not None


def mark_read(host: str, sig: str) -> None:
    with db.db() as c:
        c.execute("INSERT OR IGNORE INTO read_pages (host, sig, created_at) VALUES (?,?,?)", (host or "", sig, db.now()))
