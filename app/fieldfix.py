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
    if field_type == "number" and is_date_answer(intended):  # a number box holds only the date's year ("End date year")
        from .filler import parse_date
        year = parse_date(intended)[2]
        return bool(year) and current.strip() == str(year)
    if field_type in DATES or (field_type in TEXTLIKE and is_date_answer(intended)):
        return _same_date(intended, current)
    if field_type == "tel":
        return bool(re.sub(r"\D", "", intended)) and re.sub(r"\D", "", intended) == re.sub(r"\D", "", current)
    if field_type in TEXTLIKE:
        return bool(current.strip()) and _alnum(intended) == _alnum(current)
    if field_type == "radio":  # a styled radio (Workday) can ignore the click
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


def format_digits(value: str, pattern: str) -> str | None:
    """The answer's digits typed into pattern's X's ("(XXX) XXX-XXXX"); the last digits when there are more."""
    digits = re.sub(r"\D", "", value or "")
    n = (pattern or "").count("X")
    if not n or len(digits) < n:
        return None
    it = iter(digits[-n:])
    return re.sub("X", lambda m: next(it), pattern)


def _expected(value: str, fix: dict) -> str:
    """What the field should hold after fix."""
    if fix.get("fix") == "digits":
        return format_digits(value, fix.get("pattern", "")) or value
    return value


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
ERROR_JS = r"""
(el) => {
  // The error text the site shows for this field: aria-describedby / aria-errormessage targets, an "<id>-err(or)"
  // element, or error-looking elements in the field's own small block (one that holds no other field).
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const visible = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
  const ctrls = b => b.querySelectorAll('input, select, textarea, [role=combobox]').length;
  const out = [];
  for (const attr of ['aria-describedby', 'aria-errormessage'])
    for (const i of (el.getAttribute(attr) || '').split(/\s+/).filter(Boolean)) { const e = document.getElementById(i); if (e) out.push(e); }
  for (const suf of ['-err', '-error', '_error']) { const e = el.id && document.getElementById(el.id + suf); if (e) out.push(e); }
  let box = el.parentElement;
  while (box && box !== document.body && ctrls(box.parentElement || box) <= 1) box = box.parentElement;
  if (box && box !== document.body && ctrls(box) <= 1)
    out.push(...box.querySelectorAll('[role=alert], .error, [class*=error], [class*=invalid], [class*=Error]'));
  const text = [...new Set(out)].filter(visible).map(e => clean(e.innerText || e.textContent)).filter(Boolean);
  return {error: [...new Set(text)].join(' ').slice(0, 300), invalid: el.getAttribute('aria-invalid') === 'true'};
}
"""

INFO_JS = r"""
([sel, errorJs]) => {
  // This field only: its placeholder, its own HTML (with its label, values removed) and error text next to it.
  const el = document.querySelector(sel);
  if (!el) return null;
  let box = el.closest('label') || el.parentElement;
  const ctrls = b => b.querySelectorAll('input, select, textarea, button, [role=combobox], [role=button]').length;
  for (let up = box; up && up !== document.body && ctrls(up) <= 2; up = up.parentElement) box = up;
  const copy = box.cloneNode(true);
  copy.querySelectorAll('input, textarea').forEach(x => { x.removeAttribute('value'); x.textContent = ''; });
  copy.querySelectorAll('button, [type=submit]').forEach(x => x.remove());
  const err = (new Function('return ' + errorJs))()(el);
  return {placeholder: el.getAttribute('placeholder') || '', html: copy.outerHTML.slice(0, 2000), error: err.error};
}
"""

ALERTS_JS = r"""
() => [...document.querySelectorAll('[role=alert], [aria-live=assertive]')]
  .filter(e => e.offsetWidth || e.offsetHeight || e.getClientRects().length)
  .map(e => (e.innerText || '').replace(/\s+/g, ' ').trim()).filter(Boolean).map(t => t.slice(0, 200))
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
        got = page.evaluate(INFO_JS, [f.selector, ERROR_JS.strip()]) or {}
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
    elif kind == "digits":
        text = format_digits(value, fix.get("pattern", ""))
        if not text:
            raise ValueError(f"too few digits: {value!r}")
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
    if fix.get("fix") == "digits":
        return re.sub(r"\D", "", cur) == re.sub(r"\D", "", _expected(value, fix))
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


# ---- the site's errors after Next ----
def field_error(page, f) -> str:
    """What the site says is wrong with this field ("" when nothing, or "invalid" when only marked invalid)."""
    try:
        got = page.eval_on_selector(f.selector, ERROR_JS.strip()) or {}
    except Exception:
        return ""
    return got.get("error") or ("invalid" if got.get("invalid") else "")


def page_alerts(page) -> list[str]:
    try:
        return list(dict.fromkeys(page.evaluate(ALERTS_JS) or []))
    except Exception:
        return []


def fix_flagged(page, items, fixer=None):
    """After Next was refused: for each (field, answer typed) the site flagged, forget a saved fix it still rejects
    and try one fix Claude picks. Returns (pending, flagged): pending = [(host, field, fix)] to save once Next moves;
    flagged = [(label, error)] still for C (no answer, no fix, or the fix failed)."""
    from .filler import site_host
    host = site_host(page.url)
    pending, flagged = [], []
    for f, value in items:
        err = field_error(page, f)
        if not err:
            continue
        if not (value or "").strip():
            flagged.append((f.label, err))
            continue
        _quietly(forget_fix, host, _key(f.label), f.field_type)
        fix = {"fix": "none"}
        if fixer is not None:
            info = {**field_info(page, f), "error": err, "intended": value, "current": _current(page, f)}
            try:
                pick = fixer(info)
                fix = pick.model_dump() if hasattr(pick, "model_dump") else dict(pick)
            except Exception as e:
                if type(e).__name__ == "AIStop":
                    set_fixer(None)
                    fixer = None
        fix = {k: fix.get(k, "") for k in ("fix", "pattern", "text")}
        if fix["fix"] not in ("", "none"):
            try:
                apply_fix(page, f, value, fix)
                _settle(page, f)
                pending.append((host, f, fix))
                continue
            except Exception:
                pass
        flagged.append((f.label, err))
    return pending, flagged
