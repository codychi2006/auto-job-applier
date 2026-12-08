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
