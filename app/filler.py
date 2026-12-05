"""Assisted application filler.

Opens the application in a visible browser, fills what it knows, uploads files, highlights drafted
writing answers, and stops. It never clicks a submit/apply button: C reviews and submits.
"""
import queue
import re
import shutil
import threading
from concurrent.futures import Future
from dataclasses import dataclass, field as dfield
from pathlib import Path

from .config import data_dir
from .sources.base import is_blocked

SUBMIT_PATTERN = re.compile(r"submit|apply|send|finish|complete", re.I)

PROFILE_MAP: dict[str, list[str]] = {
    "first_name": [r"^first\s*name", r"^given name", r"^preferred first name"],
    "last_name": [r"^last\s*name", r"^family name", r"^surname"],
    "_full_name": [r"^full\s*name", r"^(your )?name$", r"^legal name"],
    "email": [r"e-?mail"],
    "phone": [r"phone", r"mobile"],
    "linkedin": [r"linkedin"],
    "github": [r"github"],
    "website": [r"website", r"portfolio", r"personal (site|url)"],
    "location": [r"^(current )?location", r"^city", r"where are you (based|located)"],
    "school": [r"^school", r"university", r"college", r"institution"],
    "degree": [r"^degree"],
    "major": [r"major", r"discipline", r"field of study"],
    "grad_date": [r"graduation", r"grad(uation)? date"],
    "gpa": [r"\bgpa\b"],
}
_RESUME = re.compile(r"resume|r[ée]sum[ée]|\bcv\b", re.I)
_COVER = re.compile(r"cover", re.I)

SCAN_JS = r"""
() => {
  const clean = s => (s || '').replace(/\*/g, '').replace(/\s+/g, ' ').trim();
  const visible = el => el.type === 'file' || !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const own = el => {
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) return clean(l.innerText); }
    const wrap = el.closest('label');
    if (wrap && el.type !== 'radio') { const c = wrap.cloneNode(true); c.querySelectorAll('input,select,textarea').forEach(x => x.remove()); return clean(c.innerText); }
    if (el.getAttribute('aria-label')) return clean(el.getAttribute('aria-label'));
    const lb = el.getAttribute('aria-labelledby');
    if (lb) { const t = lb.split(' ').map(id => document.getElementById(id)).filter(Boolean).map(x => x.innerText).join(' '); if (t) return clean(t); }
    return '';
  };
  const sel = el => {
    if (el.id) return '#' + CSS.escape(el.id);
    if (el.name) return `${el.tagName.toLowerCase()}[name="${el.name.replace(/"/g, '\\"')}"]`;
    const all = Array.from(document.querySelectorAll(el.tagName));
    return `${el.tagName.toLowerCase()} >> nth=${all.indexOf(el)}`;
  };
  const out = []; const seenRadio = new Set();
  for (const el of document.querySelectorAll('input, select, textarea')) {
    const type = el.tagName === 'INPUT' ? (el.type || 'text').toLowerCase() : el.tagName.toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset'].includes(type) || el.disabled || !visible(el)) continue;
    if (type === 'radio') {
      if (seenRadio.has(el.name)) continue; seenRadio.add(el.name);
      const group = Array.from(document.querySelectorAll(`input[type=radio][name="${el.name}"]`));
      const fs = el.closest('fieldset'); const legend = fs && fs.querySelector('legend');
      out.push({selector: `input[type=radio][name="${el.name}"]`, label: clean(legend ? legend.innerText : el.name),
                field_type: 'radio', required: group.some(r => r.required),
                options: group.map(r => clean((r.closest('label') || {}).innerText || r.value))});
      continue;
    }
    let label = own(el) || clean(el.placeholder) || clean(el.name);
    const options = type === 'select' ? Array.from(el.options).filter(o => o.value !== '' && !/^(--|select)/i.test(o.text.trim())).map(o => clean(o.text)) : [];
    out.push({selector: sel(el), label, field_type: type, required: !!el.required, options});
  }
  return out;
}
"""


@dataclass
class Field:
    selector: str
    label: str
    field_type: str
    required: bool = False
    options: list[str] = dfield(default_factory=list)


@dataclass
class PlanQuestion:
    field: Field
    lookup: object  # answers.Lookup


@dataclass
class FillPlan:
    known: dict = dfield(default_factory=dict)          # selector -> value
    known_fields: list = dfield(default_factory=list)   # Field
    questions: list = dfield(default_factory=list)      # PlanQuestion
    resume_selector: str | None = None
    cover_selector: str | None = None
    manual: bool = False


def scan_form(page) -> list[Field]:
    return [Field(**f) for f in page.evaluate(SCAN_JS)]


def _profile_value(label: str, profile: dict) -> str | None:
    l = label.lower()
    for key, pats in PROFILE_MAP.items():
        if any(re.search(p, l) for p in pats):
            if key == "_full_name":
                v = f"{profile.get('first_name', '')} {profile.get('last_name', '')}".strip()
            else:
                v = profile.get(key, "")
            return v or None
    return None


def plan_fill(fields: list[Field], profile: dict, lookup) -> FillPlan:
    """Pure: decide what is known from the profile and what must be asked. lookup(label, field_type) -> Lookup."""
    plan = FillPlan()
    for f in fields:
        if f.field_type == "file":
            if _COVER.search(f.label) and not plan.cover_selector:
                plan.cover_selector = f.selector
            elif _RESUME.search(f.label) and not plan.resume_selector:
                plan.resume_selector = f.selector
            continue
        if f.field_type not in ("select", "radio", "checkbox"):
            v = _profile_value(f.label, profile)
            if v:
                plan.known[f.selector] = v
                plan.known_fields.append(f)
                continue
        plan.questions.append(PlanQuestion(f, lookup(f.label, f.field_type)))
    return plan


def _set(page, f: Field, value: str) -> None:
    if f.field_type == "select":
        try:
            page.select_option(f.selector, label=value, timeout=3000)
        except Exception:
            page.select_option(f.selector, value=value, timeout=3000)
    elif f.field_type == "radio":
        for r in page.query_selector_all(f.selector):
            text = r.evaluate("e => ((e.closest('label') || {}).innerText || e.value).trim()")
            if text.lower() == value.strip().lower() or (r.get_attribute("value") or "").lower() == value.strip().lower():
                r.check()
                return
    elif f.field_type == "checkbox":
        if value.strip().lower() in ("yes", "true", "checked", "1", "on"):
            page.check(f.selector)
        else:
            page.uncheck(f.selector)
    else:
        page.fill(f.selector, value)


def fill(page, plan: FillPlan, answers: dict, resume_path=None, cover_letter_path=None,
         drafted: set | None = None) -> None:
    """Fill known profile values and C's answers; upload files; never click submit."""
    by_sel = {f.selector: f for f in plan.known_fields}
    by_sel.update({q.field.selector: q.field for q in plan.questions})
    for sel, value in {**plan.known, **answers}.items():
        f = by_sel.get(sel)
        if f and value not in (None, ""):
            try:
                _set(page, f, str(value))
            except Exception:
                pass  # best effort; C sees the empty field and fills it
    if resume_path and plan.resume_selector:
        page.set_input_files(plan.resume_selector, str(resume_path))
    if cover_letter_path and plan.cover_selector:
        page.set_input_files(plan.cover_selector, str(cover_letter_path))
    for sel in drafted or ():
        page.eval_on_selector(sel, "e => { e.style.outline = '3px solid #ffcc00'; "
                                   "e.title = 'Drafted by the job applier: check before submitting'; }")


def is_manual(job) -> bool:
    url = job["apply_url"] or job["url"]
    return bool(is_blocked(url) or (dict(job).get("apply_mode") == "manual"))


# ---- visible browser, owned by one worker thread (Playwright sync objects are thread-bound) ----
class BrowserSession:
    def __init__(self):
        self._q: queue.Queue = queue.Queue()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._pages: dict[int, object] = {}
        self._thread.start()

    def _run(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            profile_dir = str(data_dir() / "browser")
            try:
                ctx = p.chromium.launch_persistent_context(profile_dir, headless=False, channel="chrome")
            except Exception:
                exe = shutil.which("google-chrome") or shutil.which("chromium")
                ctx = p.chromium.launch_persistent_context(profile_dir, headless=False, executable_path=exe)
            while True:
                fn, fut = self._q.get()
                if fn is None:
                    break
                try:
                    fut.set_result(fn(ctx))
                except Exception as e:
                    fut.set_exception(e)
            ctx.close()

    def call(self, fn, timeout=120):
        fut: Future = Future()
        self._q.put((fn, fut))
        return fut.result(timeout=timeout)

    def open_job(self, job, profile: dict, lookup) -> FillPlan:
        url = job["apply_url"] or job["url"]

        def go(ctx):
            page = self._pages.get(job["id"])
            if page is None or page.is_closed():
                page = ctx.new_page()
                self._pages[job["id"]] = page
            if is_manual(job):
                page.goto(url)  # opened for C to use by hand; nothing is read or filled
                return FillPlan(manual=True)
            page.goto(url, wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            return plan_fill(scan_form(page), profile, lookup)
        return self.call(go)

    def fill_job(self, job_id: int, plan: FillPlan, answers: dict, resume_path, cover_letter_path=None,
                 drafted=None) -> None:
        def go(ctx):
            page = self._pages[job_id]
            page.bring_to_front()
            fill(page, plan, answers, resume_path, cover_letter_path, drafted)
        self.call(go)


_session: BrowserSession | None = None


def session() -> BrowserSession:
    global _session
    if _session is None:
        _session = BrowserSession()
    return _session
