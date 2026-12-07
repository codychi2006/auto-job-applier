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


# ---- in the page ----
INFO_JS = r"""
(sel) => {
  // This field only: its placeholder, its own HTML (with its label, values removed) and error text next to it.
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const el = document.querySelector(sel);
  if (!el) return null;
  let box = el.closest('label') || el.parentElement;
  const ctrls = b => b.querySelectorAll('input, select, textarea, button, [role=combobox], [role=button]').length;
  for (let up = box; up && up !== document.body && ctrls(up) <= 2; up = up.parentElement) box = up;
  const copy = box.cloneNode(true);
  copy.querySelectorAll('input, textarea').forEach(x => { x.removeAttribute('value'); x.textContent = ''; });
  copy.querySelectorAll('button, [type=submit]').forEach(x => x.remove());
  const ids = (el.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean);
  const errs = ids.map(i => document.getElementById(i)).filter(Boolean)
    .concat(Array.from(box.querySelectorAll('[role=alert], .error, [class*=error], [class*=invalid]')));
  const id = el.id && document.getElementById(el.id + '-err');
  if (id) errs.push(id);
  return {placeholder: el.getAttribute('placeholder') || '', html: copy.outerHTML.slice(0, 2000),
          error: clean(errs.map(e => e.innerText || e.textContent).join(' ')).slice(0, 300)};
}
"""

LABEL_CLICK_JS = """e => { const l = (e.id && document.querySelector(`label[for="${CSS.escape(e.id)}"]`)) || e.closest('label')
  || e.parentElement; (l || e).click(); }"""


def _settle(page, f) -> None:
    """Leave the field the way a person does, so sites that check on blur / change have checked it."""
    try:
        page.eval_on_selector(f.selector, "e => { e.dispatchEvent(new Event('change', {bubbles: true})); e.blur(); }")
    except Exception:
        pass
    page.wait_for_timeout(150)


def _current(page, f) -> str:
    from .filler import read_current
    try:
        return read_current(page, [f]).get(f.selector, "") or ""
    except Exception:
        return ""


def field_info(page, f) -> dict:
    try:
        got = page.evaluate(INFO_JS, f.selector) or {}
    except Exception:
        got = {}
    return {"label": f.label, "field_type": f.field_type, "placeholder": got.get("placeholder", ""),
            "html": got.get("html", ""), "error": got.get("error", "")}


def apply_fix(page, f, value: str, fix: dict) -> None:
    """Run one fix from the fixed list on this field only."""
    from . import filler
    kind = fix.get("fix")
    if kind == "format":
        text = format_date(value, fix.get("pattern", ""))
        if not text:
            raise ValueError(f"not a date: {value!r}")
        filler.type_into(page, f.selector, text)
    elif kind == "type_keys":
        filler.type_into(page, f.selector, value)
    elif kind == "type_enter":
        filler.type_into(page, f.selector, value)
        page.press(f.selector, "Enter")
    elif kind == "type_pick_first":
        page.fill(f.selector, "", timeout=3000)
        page.click(f.selector, timeout=3000)
        page.keyboard.type(fix.get("text") or value, delay=30)
        opts = filler._wait_for_options(page, None)
        if not opts:
            raise ValueError("no suggestions")
        filler._click_option(page, 0)
    elif kind == "click_label":
        page.eval_on_selector(f.selector, LABEL_CLICK_JS)
    else:
        raise ValueError(f"unknown fix {kind!r}")
    page.wait_for_timeout(150)


def _fixed(page, f, value, fix) -> bool:
    try:
        apply_fix(page, f, value, fix)
    except Exception:
        return False
    _settle(page, f)
    want = value if fix.get("fix") != "type_pick_first" else None
    cur = _current(page, f)
    if want is None:  # picked a suggestion: it holds the site's wording of the answer
        return bool(cur.strip())
    return bool(stuck(f.field_type, value, cur))


def _quietly(fn, *a) -> None:
    try:
        fn(*a)
    except Exception:
        pass


_fixer = {"fn": None}


def set_fixer(fn) -> None:
    """fn(info) -> FieldFix (Claude); None: no new fixes are worked out (saved ones still apply)."""
    _fixer["fn"] = fn


def set_checked(page, f, value: str, setter, fixer="default") -> str | None:
    """Set the field and check it took the value: a saved fix for this site and field first, else setter, else
    one fix picked by fixer (Claude), saved when it works. Returns None when the field holds the value, else what
    to tell C. Fields this doesn't check (choices, files) are just set, and their errors are raised as before."""
    from .filler import site_host
    if stuck(f.field_type, value, "") is None or f.field_type == "date_parts":
        setter(page, f, value)
        return None
    fixer = _fixer["fn"] if fixer == "default" else fixer
    host = site_host(page.url)
    try:
        rule = saved_fix(host, f.label, f.field_type)
    except Exception:  # no rule store (e.g. the database is unavailable): fill the plain way
        rule = None
    if rule:
        if _fixed(page, f, value, rule):
            _quietly(used_fix, host, f.label, f.field_type)
            return None
        _quietly(forget_fix, host, _key(f.label), f.field_type)
    try:
        setter(page, f, value)
    except Exception:
        pass
    _settle(page, f)
    cur = _current(page, f)
    if stuck(f.field_type, value, cur):
        return None
    if fixer is not None:
        info = {**field_info(page, f), "intended": value, "current": cur}
        try:
            pick = fixer(info)
            fix = pick.model_dump() if hasattr(pick, "model_dump") else dict(pick)
        except Exception as e:
            if type(e).__name__ == "AIStop":
                set_fixer(None)
            fix = {"fix": "none"}
        if fix.get("fix") not in (None, "none") and _fixed(page, f, value, fix):
            _quietly(save_fix, host, f.label, f.field_type, {k: fix.get(k, "") for k in ("fix", "pattern", "text")})
            return None
    return f"Couldn't fill “{f.label}” with “{value}”. Fill it in the tab yourself."
