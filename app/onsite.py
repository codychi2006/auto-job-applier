"""LinkedIn, Handshake, Indeed and Glassdoor pages C has open in the app's browser.

Nothing here fetches or browses those sites. It reads the page C is looking at when C presses a button.
"""
import dataclasses
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

from . import db
from .sources.base import html_to_text, make_job, url_key

SITES = {"linkedin.com": "linkedin", "joinhandshake.com": "handshake", "indeed.com": "indeed",
         "glassdoor.com": "glassdoor"}
ONSITE_HOSTS = list(SITES)


def site_for(url: str) -> str | None:
    host = (urlparse(url or "").hostname or "").lower()
    for domain, site in SITES.items():
        if host == domain or host.endswith("." + domain):
            return site
    return None


def external_id_for(site: str, url: str) -> str:
    p = urlparse(url)
    q = parse_qs(p.query)
    for key in ("currentJobId", "jk", "jobListingId"):
        if q.get(key):
            return q[key][0]
    m = re.search(r"/jobs?/(?:view/)?(\d+)", p.path) or re.search(r"(\d{4,})", p.path)
    return m.group(1) if m else (url_key(url) or url)


def _text(soup, *selectors) -> str:
    for sel in selectors:
        el = soup.select_one(sel)
        if el:
            t = re.sub(r"\s+", " ", el.get_text(" ")).strip()
            if t:
                return t
    return ""


def _meta(soup, prop) -> str:
    el = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
    return (el.get("content") or "").strip() if el else ""


def _from_page(site: str, soup) -> dict:
    title = _text(soup, ".job-details-jobs-unified-top-card__job-title", ".top-card-layout__title",
                  ".jobsearch-JobInfoHeader-title", "h1")
    company = _text(soup, ".job-details-jobs-unified-top-card__company-name", ".topcard__org-name-link",
                    "[data-company-name]", "[data-testid=inlineHeader-companyName]", "a[href*='/employers/']",
                    "a[href^='/e/']", "a[href*='/company/']")
    loc = _text(soup, ".job-details-jobs-unified-top-card__primary-description-container",
                ".topcard__flavor--bullet", "[data-testid=job-location]", "[data-testid=inlineHeader-companyLocation]")
    loc = loc.split(" · ")[0].strip()
    desc_el = (soup.select_one("#job-details") or soup.select_one(".description__text")
               or soup.select_one("#jobDescriptionText") or soup.select_one("[class*=description]"))
    desc = html_to_text(str(desc_el)) if desc_el else _meta(soup, "og:description")
    if not title:
        og = _meta(soup, "og:title") or (soup.title.get_text() if soup.title else "")
        title = re.split(r"\s+[|\-–]\s+", og)[0].strip()
    return {"title": title, "company": company, "location": loc, "description": desc}


def extract_job(url: str, html: str) -> dict | None:
    """The job on the page C has open, as a make_job dict, or None if it can't be read."""
    site = site_for(url)
    if not site:
        return None
    from .sources.careers_page import _from_jsonld
    soup = BeautifulSoup(html or "", "html.parser")
    try:
        found = _from_jsonld(html or "", url)
    except Exception:
        found = []
    data = {"title": found[0]["title"], "company": found[0]["company"], "location": found[0]["location"],
            "description": found[0]["description"], "remote": found[0]["remote"]} if found else {}
    page = _from_page(site, soup)
    for k, v in page.items():
        if not data.get(k):
            data[k] = v
    if not data.get("title"):
        return None
    return make_job(source=site, external_id=external_id_for(site, url), url=url, apply_mode="manual", **data)


@dataclass
class AddResult:
    job_id: int
    created: bool
    already_known: bool
    known_source: str | None


def _source(job_id: int) -> str | None:
    with db.db() as c:
        r = c.execute("SELECT source FROM jobs WHERE id=?", (job_id,)).fetchone()
    return r["source"] if r else None


def add_job(job: dict) -> AddResult:
    """Save a job read from an onsite page (unless the app has it) and record it for the overlap counts."""
    site = job["source"]
    existing = db.job_id_for(site, job["external_id"]) or db.find_duplicate(job)
    created = False
    if existing is None:
        db.upsert_job(job)
        existing = db.job_id_for(site, job["external_id"])
        created = True
        from . import prescore
        try:
            prescore.rescore_all()
        except Exception:
            pass
    src = _source(existing)
    known = src is not None and src not in SITES.values()
    with db.db() as c:
        c.execute("INSERT OR IGNORE INTO onsite_seen(site, external_id, job_id, already_known, seen_at) "
                  "VALUES(?,?,?,?,?)", (site, job["external_id"], existing, int(known), db.now()))
    return AddResult(existing, created, known, src if known else None)


def add_job_from_page(url: str, html: str) -> AddResult | None:
    job = extract_job(url, html)
    return add_job(job) if job else None


def seen_counts() -> dict[str, dict]:
    out: dict[str, dict] = {}
    with db.db() as c:
        for r in c.execute("SELECT site, already_known, COUNT(*) n FROM onsite_seen GROUP BY site, already_known"):
            d = out.setdefault(r["site"], {"added": 0, "known": 0})
            d["known" if r["already_known"] else "added"] += r["n"]
    return out


# ---- one form step ----
@dataclass
class StepState:
    job_id: int
    plan: object          # filler.FillPlan
    filled: dict          # selector -> value the app typed in


def _norm(v) -> str:
    return (v or "").replace("\r\n", "\n").strip()


def step_values(plan, current: dict, prev: StepState | None) -> dict:
    """What to type into this step now: profile values and saved answers, but never over what C typed.
    A field is touched only when it's empty or still holds the value the app put there."""
    from .filler import CHOICE_TYPES
    wanted = dict(plan.known)
    for q in plan.questions:
        if not q.no_memory and q.lookup is not None and q.lookup.answer:
            wanted[q.field.selector] = q.lookup.answer
    types = {f.selector: f.field_type for f in plan.known_fields}
    types.update({q.field.selector: q.field.field_type for q in plan.questions})
    before = prev.filled if prev else {}
    out = {}
    for sel, value in wanted.items():
        if types.get(sel) in ("radio", "checkbox"):  # their state isn't read back: set them once only
            if sel not in before:
                out[sel] = value
            continue
        now = _norm(current.get(sel))
        if not now or (sel in before and now == _norm(before[sel])):
            out[sel] = value
    return out


def highlight_selectors(plan) -> list[str]:
    """Fields C should look at: every question not answered automatically, and the file inputs."""
    out = [q.field.selector for q in plan.questions if not (q.lookup is not None and q.lookup.auto and q.lookup.answer)]
    return out + [s for s in (plan.resume_selector, plan.cover_selector) if s]


def safe_lookup(lookup):
    """Wrap an answer lookup so a Claude failure falls back to exact matches from answer memory."""
    from .answers import Lookup, rule_kind

    def go(label, ftype):
        try:
            return lookup(label, ftype)
        except Exception:
            try:
                from .runner import no_ai_lookup
                return no_ai_lookup(label, ftype)
            except Exception:
                return Lookup(None, rule_kind(label, ftype), None, False)
    return go


def learn_step(state: StepState | None, values: dict) -> int:
    """C clicked Next on a step the app filled: record what's in each field under the answer-memory rules."""
    if state is None:
        return 0
    from . import answers
    n = 0
    for q in state.plan.questions:
        sel = q.field.selector
        if q.no_memory or sel not in values:
            continue
        v, lk = _norm(values[sel]), q.lookup
        label, ftype = q.field.label, q.field.field_type
        if lk is not None and lk.auto and lk.answer:
            action = "auto" if v == _norm(lk.answer) else ("changed" if v else "cancelled")
            answers.record(label, ftype, v or lk.answer, action, state.job_id, lk.question_id)
        elif not v:
            if lk is None or not lk.question_id or sel not in state.filled:
                continue
            answers.record(label, ftype, lk.answer or "", "cancelled", state.job_id, lk.question_id)
        elif lk is None or lk.question_id is None:
            answers.record(label, ftype, v, "new", state.job_id, None, kind=lk.kind if lk else None)
        else:
            action = "confirmed" if v == _norm(lk.answer) else "changed"
            answers.record(label, ftype, v, action, state.job_id, lk.question_id)
        n += 1
    return n


def _default_lookup(label, ftype):
    from . import answers
    return answers.lookup(label, ftype)


class OnsiteAssistant:
    """Handles the toolbar's buttons. Each handler is called on the browser thread, so it returns at once and
    does its work on a worker thread; page access goes back through session.call()."""

    def __init__(self, session_getter, lookup=_default_lookup, profile=None):
        self._session = session_getter
        self._lookup = safe_lookup(lookup)
        self._profile = profile or db.get_profile
        self._steps: dict[int, StepState] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _spawn(fn, *args):
        threading.Thread(target=fn, args=args, daemon=True).start()

    def _status(self, page, text: str) -> None:
        try:
            self._session().call(lambda ctx: page.evaluate("t => window.__ajaStatus && window.__ajaStatus(t)", text))
        except Exception:
            pass

    def fill(self, page):
        self._spawn(self._fill, page)

    def add(self, page):
        self._spawn(self._add, page)

    def save(self, page):
        self._spawn(self._save, page)

    def next(self, page, values):
        with self._lock:
            state = self._steps.pop(id(page), None)
        self._spawn(self._learn, page, state, dict(values or {}))

    # ---- workers ----
    def _fill(self, page):
        from . import filler
        try:
            s = self._session()

            def scan(ctx):
                root = page.evaluate(filler.ROOT_JS)
                return root, filler.scan_form(page, root), page.url, page.content()
            root, fields, url, html = s.call(scan)
            if not fields:
                return self._status(page, "No form found on this page. Click Easy Apply (or Apply) first.")
            job = extract_job(url, html)
            job_id = add_job(job).job_id if job else None
            plan = filler.plan_fill(fields, self._profile(), lambda label, ftype: None)
            pending = [q for q in plan.questions if not q.no_memory]
            if pending:
                from . import ai
                with ThreadPoolExecutor(max_workers=ai.parallel_limit()) as pool:
                    for q, lk in zip(pending, pool.map(lambda q: self._lookup(q.field.label, q.field.field_type),
                                                       pending)):
                        q.lookup = lk
            with self._lock:
                prev = self._steps.get(id(page))
            if prev is not None and prev.plan is not None:
                same = {q.field.selector for q in prev.plan.questions} | set(prev.plan.known)
                if not same & ({q.field.selector for q in plan.questions} | set(plan.known)):
                    prev = None  # a different step
            marks = highlight_selectors(plan)
            ask = [{"selector": q.field.selector, "type": q.field.field_type}
                   for q in plan.questions if not q.no_memory]

            def put(ctx):
                current = filler.read_values(page, [f for f in fields])
                values = step_values(plan, current, prev)
                # fill() also types plan.known; only the chosen values may be typed here
                filler.fill(page, dataclasses.replace(plan, known={}), values)
                filler.mark_for_review(page, marks)
                page.evaluate("f => { window.__ajaFields = f; }", ask)
                return values
            values = s.call(put)
            with self._lock:
                filled = dict(prev.filled) if prev else {}
                filled.update(values)
                self._steps[id(page)] = StepState(job_id, plan, filled)
            if job_id:
                row = db.get_job(job_id)
                if row and row["status"] in ("new", "saved"):
                    db.update_job(job_id, status="ready")
            need = len(marks)
            self._status(page, f"Filled {len(values)}." + (f" {need} need you (yellow)." if need else "")
                         + " Click Next yourself; your answers are remembered.")
        except Exception as e:
            self._status(page, f"Couldn't fill this step: {e}")

    def _add(self, page):
        try:
            url, html = self._session().call(lambda ctx: (page.url, page.content()))
            job = extract_job(url, html)
            if job is None:
                return self._status(page, "Couldn't read a job on this page.")
            r = add_job(job)
            if r.already_known:
                msg = f"Already had this job (from {r.known_source})."
            elif r.created:
                msg = f"Added: {job['title']} at {job['company'] or 'unknown company'}."
            else:
                msg = "Already saved."
            self._status(page, msg)
        except Exception as e:
            self._status(page, f"Couldn't add this job: {e}")

    def _save(self, page):
        try:
            url, html = self._session().call(lambda ctx: (page.url, page.content()))
            from .config import data_dir
            d = data_dir() / "page-samples"
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"{site_for(url) or 'page'}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.html"
            path.write_text(html, encoding="utf-8")
            self._status(page, f"Saved to {path}")
        except Exception as e:
            self._status(page, f"Couldn't save the page: {e}")

    def _learn(self, page, state, values):
        try:
            n = learn_step(state, values)
            if n:
                self._status(page, f"Remembered {n} answer{'s' if n != 1 else ''}.")
        except Exception as e:
            self._status(page, f"Couldn't save your answers: {e}")
