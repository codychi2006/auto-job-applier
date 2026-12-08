"""Answer memory for application questions.

Short answers: saved and filled by themselves from then on (AUTO_AFTER); a change C types is trusted too; a skip
(cancel) stops the trust until C confirms the answer again. A saved writing answer is reused as is (not when it names another company);
every answer is logged.
"""
import re
from dataclasses import dataclass

from . import db

AUTO_AFTER = 1  # C chose "Trust after 1 answer": an answer C typed fills itself from then on


@dataclass
class Lookup:
    question_id: int | None
    kind: str
    answer: str | None
    auto: bool


def normalize(text: str) -> str:
    t = (text or "").lower()
    t = re.sub(r"\(required\)|\(optional\)|\*", " ", t)
    t = re.sub(r"\bunited states( of america)?\b|\bu\.s\.a?\.?|\busa\b", "us", t)
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return " ".join(w for w in t.split() if w not in ("the", "a", "an"))


def rule_kind(text: str, field_type: str) -> str:
    from .ai import _WRITING
    if field_type in ("select", "radio", "checkbox", "listbox", "combobox", "checkbox_group", "number", "date", "date_parts", "month", "email", "tel", "url", "file"):
        return "short"
    return "writing" if (field_type == "textarea" or _WRITING.search(text)) else "short"


def _default_matcher(text, cands):
    from .ai import match_question
    return match_question(text, cands)


def _default_classifier(text, field_type):
    from .ai import classify_question
    return classify_question(text, field_type)


def get(qid: int):
    with db.db() as c:
        return c.execute("SELECT * FROM questions WHERE id=?", (qid,)).fetchone()


def _count(c, kind) -> int:
    return c.execute("SELECT COUNT(*) FROM questions WHERE kind=?", (kind,)).fetchone()[0]


def lookup(text: str, field_type: str, matcher=_default_matcher, classifier=_default_classifier,
           learn: bool = True) -> Lookup:
    """The saved question this one asks: same wording, else a remembered match (question_matches), else Claude's
    match (matcher), remembered when learn. A remembered "none" holds until more questions of its kind are saved;
    then only those newer questions are compared, under the kind it already has (no new classify call)."""
    norm = normalize(text)
    stale = None  # a remembered "none": its kind, and when it was decided
    with db.db() as c:
        row = c.execute("SELECT * FROM questions WHERE norm_text=? ORDER BY id LIMIT 1", (norm,)).fetchone()
        link = None if row else c.execute("SELECT * FROM question_matches WHERE norm_text=?", (norm,)).fetchone()
        if link is not None:
            if link["question_id"] is not None:
                row = c.execute("SELECT * FROM questions WHERE id=?", (link["question_id"],)).fetchone()
            elif link["cands"] == _count(c, link["kind"]):
                return Lookup(None, link["kind"], None, False)
            elif link["kind"] and link["created_at"]:
                stale = (link["kind"], link["created_at"])
    if row is None:
        kind = stale[0] if stale else classifier(text, field_type)
        with db.db() as c:
            if stale:  # only the questions saved (or changed) since it last found no match
                cands = c.execute("SELECT id, text FROM questions WHERE kind=? AND updated_at>=?", stale).fetchall()
            else:
                cands = c.execute("SELECT id, text FROM questions WHERE kind=?", (kind,)).fetchall()
            total = _count(c, kind)
        qid = matcher(text, [dict(r) for r in cands]) if cands else None
        row = get(qid) if qid else None
        if learn:
            with db.db() as c:
                c.execute("INSERT OR REPLACE INTO question_matches (norm_text, text, question_id, kind, cands, created_at) "
                          "VALUES (?,?,?,?,?,?)", (norm, text, row["id"] if row else None, kind, total, db.now()))
        if row is None:
            return Lookup(None, kind, None, False)
    return Lookup(row["id"], row["kind"], row["answer"], _trusted(row))


def _trusted(row) -> bool:
    """Short answers C gave (see AUTO_AFTER) and didn't skip since; a saved essay as soon as C wrote it (C chose to reuse past
    essays; see essay_written_for for the guard against another company's essay)."""
    if row["kind"] == "writing":
        return bool((row["answer"] or "").strip())
    return bool(row["auto"])


def essay_written_for(qid: int) -> str:
    """The company of the job the current answer to this question was written for ('' when unknown)."""
    with db.db() as c:
        r = c.execute("SELECT j.company FROM question_log l JOIN jobs j ON j.id = l.job_id WHERE l.question_id=? "
                      "AND l.action IN ('new','changed') ORDER BY l.id DESC LIMIT 1", (qid,)).fetchone()
    return (r["company"] or "") if r else ""


def match_link(text: str) -> dict | None:
    """The remembered match for this wording (question_matches row), or None."""
    with db.db() as c:
        r = c.execute("SELECT * FROM question_matches WHERE norm_text=?", (normalize(text),)).fetchone()
    return dict(r) if r else None


def question_matches() -> list[dict]:
    """Wordings Claude matched to a saved question (or to none), with that question's text."""
    with db.db() as c:
        return [dict(r) for r in c.execute(
            "SELECT m.*, q.text AS question FROM question_matches m LEFT JOIN questions q ON q.id = m.question_id "
            "ORDER BY m.created_at DESC")]


def forget_question_match(norm_text: str) -> None:
    with db.db() as c:
        c.execute("DELETE FROM question_matches WHERE norm_text=?", (norm_text,))


@dataclass
class Reading:
    question: str      # the plain question (the label when it's already clear)
    is_question: bool  # False: placeholder/helper text, nothing to answer
    answer_type: str   # yes_no | choice | search | date | number | text | writing | "" (unknown)


def read_field(label: str, field_type: str, options=(), context: str = "", interpreter=None,
               force: bool = False) -> Reading:
    """What a form field asks: a remembered reading, the label when it's already a saved question, else Claude's
    reading (interpreter(label, field_type, options, context) -> FieldMeaning, or (question, kind)), remembered.
    force (with an interpreter): ask Claude again and replace what was remembered."""
    raw = label.strip() or (context or "").strip()[:200]
    key = normalize(raw)
    if not key:
        return Reading(raw, True, "")
    with db.db() as c:
        row = c.execute("SELECT plain, is_question, answer_type FROM question_aliases WHERE norm_raw=?", (key,)).fetchone()
        if force and interpreter is not None:
            row = None
        elif row:
            return Reading(row["plain"], row["is_question"] != 0, row["answer_type"] or "")
        elif label.strip() and c.execute("SELECT 1 FROM questions WHERE norm_text=?", (key,)).fetchone():
            return Reading(raw, True, "")
    if interpreter is None:
        return Reading(raw, True, "")
    try:
        out = interpreter(label, field_type, list(options or []), context or "")
    except Exception:
        return Reading(raw, True, "")
    if isinstance(out, tuple):
        plain, kind, is_q, atype = out[0], out[1], True, ""
    else:
        plain, kind, is_q, atype = out.question, out.kind, out.is_question, out.answer_type
    plain = " ".join((plain or "").split()) or raw
    with db.db() as c:
        c.execute("INSERT OR REPLACE INTO question_aliases(norm_raw, plain, kind, updated_at, is_question, answer_type) "
                  "VALUES(?,?,?,?,?,?)", (key, plain, kind, db.now(), int(bool(is_q)), atype))
    return Reading(plain, bool(is_q), atype or "")


def plain_question(label: str, field_type: str, options=(), context: str = "", interpreter=None) -> str:
    """The plain question a form field asks (see read_field)."""
    return read_field(label, field_type, options, context, interpreter).question


def record(question_text: str, field_type: str, answer: str, action: str, job_id: int | None,
           question_id: int | None = None, kind: str | None = None) -> int:
    """action: new | confirmed | changed | cancelled | auto. Returns the question id."""
    row = get(question_id) if question_id else None
    with db.db() as c:
        if row is None:
            k = kind or rule_kind(question_text, field_type)
            cur = c.execute("INSERT INTO questions(norm_text, text, kind, answer, confirm_streak, auto, updated_at) "
                            "VALUES(?,?,?,?,0,?,?)", (normalize(question_text), question_text, k, answer,
                                                      int(k == "short" and AUTO_AFTER <= 1), db.now()))
            qid, action = cur.lastrowid, "new"
        else:
            qid = row["id"]
            if action == "confirmed" and answer != row["answer"]:
                action = "changed"
            if action == "confirmed":
                streak = row["confirm_streak"] + 1
                auto = int(row["kind"] == "short" and streak >= AUTO_AFTER)
                c.execute("UPDATE questions SET confirm_streak=?, auto=?, updated_at=? WHERE id=?",
                          (streak, auto, db.now(), qid))
            elif action == "changed":
                c.execute("UPDATE questions SET answer=?, confirm_streak=0, auto=?, updated_at=? WHERE id=?",
                          (answer, int(row["kind"] == "short" and AUTO_AFTER <= 1), db.now(), qid))
            elif action == "cancelled":
                c.execute("UPDATE questions SET confirm_streak=0, auto=0, updated_at=? WHERE id=?", (db.now(), qid))
        c.execute("INSERT INTO question_log(question_id, job_id, answer, action, at) VALUES(?,?,?,?,?)",
                  (qid, job_id, answer, action, db.now()))
    return qid


def list_short():
    with db.db() as c:
        return c.execute("SELECT * FROM questions WHERE kind='short' ORDER BY updated_at DESC").fetchall()


def writing_history() -> list[dict]:
    with db.db() as c:
        qs = c.execute("SELECT * FROM questions WHERE kind='writing' ORDER BY updated_at DESC").fetchall()
        out = []
        for q in qs:
            logs = c.execute("SELECT answer, action, job_id, at FROM question_log WHERE question_id=? "
                             "AND action IN ('new','changed') ORDER BY id", (q["id"],)).fetchall()
            out.append({"id": q["id"], "question": q["text"], "current": q["answer"],
                        "answers": [dict(l) for l in logs]})
    return out


def set_answer(qid: int, answer: str) -> None:
    """Manual edit from the Questions page: counts as a change."""
    row = get(qid)
    if row:
        record(row["text"], "", answer, "changed", None, question_id=qid)


def delete(qid: int) -> None:
    with db.db() as c:
        c.execute("DELETE FROM questions WHERE id=?", (qid,))


def readings() -> list[dict]:
    """What Claude read odd field labels as: plain question, not a question, answer type."""
    with db.db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM question_aliases ORDER BY updated_at DESC")]


def forget_reading(norm_raw: str) -> None:
    with db.db() as c:
        c.execute("DELETE FROM question_aliases WHERE norm_raw=?", (norm_raw,))
