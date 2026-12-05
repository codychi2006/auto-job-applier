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
