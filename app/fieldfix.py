"""Check that a filled field took its value; when it didn't, fix it with a saved rule or Claude's pick from a fixed
list of safe fixes, and save a fix that works per site and field.

Fixes act only on the field itself and its own option list: never another button (no Submit / Next / Apply).
"""
import json
import re

from . import db

TEXTLIKE = ("text", "email", "tel", "url", "number", "textarea", "search", "")
DATES = ("date", "month", "date_parts")
YES = ("yes", "true", "checked", "1", "on")
_DATE_LIKE = re.compile(r"^\s*(?:\d{4}(?:-\d{1,2}){1,2}|(?:\d{1,2}[/.\-]){1,2}\d{4}|"
                        r"[A-Za-z]{3,9}\.?\s+(?:\d{1,2}(?:st|nd|rd|th)?,?\s+)?\d{4})\s*$")
_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"]


def _alnum(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def is_date_answer(value: str) -> bool:
    return bool(_DATE_LIKE.match(value or ""))


def _same_date(intended: str, current: str) -> bool:
    from .filler import parse_date
    d1, m1, y1 = parse_date(intended)
    d2, m2, y2 = parse_date(current)
    if not y1 or y1 != y2 or (m1 and m1 != m2):
        return False
    return not (d1 and d2 and d1 != d2)


def stuck(field_type: str, intended: str, current) -> bool | None:
    """Did the field take the intended value? None: this kind of field isn't checked."""
    current = current or ""
    if field_type == "checkbox":
        return (current == "Yes") == ((intended or "").strip().lower() in YES)
    if field_type in DATES or (field_type in TEXTLIKE and is_date_answer(intended)):
        return _same_date(intended, current)
    if field_type == "tel":
        return bool(re.sub(r"\D", "", intended)) and re.sub(r"\D", "", intended) == re.sub(r"\D", "", current)
    if field_type in TEXTLIKE:
        return bool(current.strip()) and _alnum(intended) == _alnum(current)
    return None


def format_date(value: str, pattern: str) -> str | None:
    """The answer as a date in pattern (MMMM, MMM, MM, M, DD, D, YYYY, YY; other characters kept), or None."""
    from .filler import parse_date
    day, month, year = parse_date(value)
    if not year:
        return None
    month, day = month or 1, day or 1
    parts = {"MMMM": _MONTHS[month - 1], "MMM": _MONTHS[month - 1][:3], "MM": f"{month:02d}", "M": str(month),
             "DD": f"{day:02d}", "D": str(day), "YYYY": f"{year:04d}", "YY": f"{year % 100:02d}"}
    return re.sub(r"MMMM|MMM|MM|M|DD|D|YYYY|YY", lambda m: parts[m.group(0)], pattern or "")


# ---- rules: (site, field wording, field type) -> fix ----
def _key(label: str) -> str:
    from .answers import normalize
    return normalize(label)


def saved_fix(host: str, label: str, field_type: str) -> dict | None:
    with db.db() as c:
        r = c.execute("SELECT fix FROM field_fixes WHERE host=? AND label_norm=? AND field_type=?",
                      (host or "", _key(label), field_type)).fetchone()
    return json.loads(r["fix"]) if r else None


def save_fix(host: str, label: str, field_type: str, fix: dict) -> None:
    with db.db() as c:
        c.execute("INSERT OR REPLACE INTO field_fixes (host, label_norm, field_type, fix, uses, created_at) "
                  "VALUES (?,?,?,?,0,?)", (host or "", _key(label), field_type, json.dumps(fix), db.now()))


def used_fix(host: str, label: str, field_type: str) -> None:
    with db.db() as c:
        c.execute("UPDATE field_fixes SET uses = uses + 1 WHERE host=? AND label_norm=? AND field_type=?",
                  (host or "", _key(label), field_type))


def forget_fix(host: str, label_norm: str, field_type: str) -> None:
    with db.db() as c:
        c.execute("DELETE FROM field_fixes WHERE host=? AND label_norm=? AND field_type=?",
                  (host or "", label_norm, field_type))


def field_fixes() -> list[dict]:
    with db.db() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM field_fixes ORDER BY host, created_at DESC")]
    for r in rows:
        r["fix"] = json.loads(r["fix"])
    return rows
