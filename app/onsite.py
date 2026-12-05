"""LinkedIn, Handshake, Indeed and Glassdoor pages C has open in the app's browser.

Nothing here fetches or browses those sites. It reads the page C is looking at when C presses a button.
"""
import re
from dataclasses import dataclass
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
