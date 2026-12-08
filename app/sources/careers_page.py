"""Company career pages: follow embedded ATS boards, otherwise read schema.org JobPosting data."""
import hashlib
import json
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from . import ats
from .base import PoliteClient, PostingClosedError, html_to_text, is_blocked, make_job, says_closed
from .base import url_key as _key


def _postings(node):
    if isinstance(node, list):
        for x in node:
            yield from _postings(x)
    elif isinstance(node, dict):
        t = node.get("@type")
        if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
            yield node
        if "@graph" in node:
            yield from _postings(node["@graph"])


def _location(p):
    locs = p.get("jobLocation") or []
    locs = locs if isinstance(locs, list) else [locs]
    out = []
    for loc in locs:
        a = (loc or {}).get("address") or {}
        if isinstance(a, str):
            out.append(a)
        else:
            out.append(", ".join(x for x in (a.get("addressLocality"), a.get("addressRegion")) if x))
    return "; ".join(x for x in out if x)


def _from_jsonld(html: str, page_url: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    host = urlparse(page_url).hostname or "page"
    jobs = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except json.JSONDecodeError:
            continue
        for p in _postings(data):
            ident = p.get("identifier")
            ident = ident.get("value") if isinstance(ident, dict) else ident
            own_url = p.get("url")
            url = own_url or page_url
            org = p.get("hiringOrganization")
            company = org.get("name") if isinstance(org, dict) else (org or host)
            jobs.append(make_job(source=f"careers:{host}",
                                 external_id=ident or hashlib.sha1(url.encode()).hexdigest()[:16],
                                 title=p.get("title", ""), company=company, location=_location(p),
                                 remote=p.get("jobLocationType") == "TELECOMMUTE", url=url,
                                 description=html_to_text(p.get("description", "")),
                                 posted_at=p.get("datePosted"), url_key=None if not own_url else _key(own_url)))
    return jobs


def _embedded_ats(html: str, page_url: str):
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(["a", "iframe"]):
        link = tag.get("href") or tag.get("src")
        if link:
            hit = ats.detect(urljoin(page_url, link))
            if hit:
                return hit
    return None


def fetch(url: str, client: PoliteClient) -> list[dict]:
    hit = ats.detect(url)
    if hit:
        return ats.fetch(*hit, client)
    html = client.get_text(url)
    jobs = _from_jsonld(html, url)
    if jobs:
        return jobs
    hit = _embedded_ats(html, url)
    return ats.fetch(*hit, client) if hit else []


def _workday_api(url: str) -> str | None:
    """The JSON address of a Workday job page (the page itself is an empty shell filled in by script)."""
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if not host.endswith(".myworkdayjobs.com"):
        return None
    parts = [x for x in p.path.split("/") if x]
    if parts and re.fullmatch(r"[a-z]{2}-[A-Z]{2}", parts[0]):  # e.g. /en-US/
        parts = parts[1:]
    if len(parts) < 3 or "job" not in parts[1:]:
        return None
    return f"https://{host}/wday/cxs/{host.split('.')[0]}/{'/'.join(parts)}"


def fetch_one(url: str, client: PoliteClient) -> dict | None:
    """One pasted job link. Returns None for blocked sites (never fetched) or when nothing is found."""
    if is_blocked(url):
        return None
    hit = ats.detect(url)
    if hit:
        for j in ats.fetch(*hit, client):
            if j["url"].rstrip("/") == url.rstrip("/") or (j.get("external_id") and j["external_id"] in url):
                return j
    api = _workday_api(url)
    if api:  # a removed posting answers HTTP 404, which the caller reads as closed
        info = (client.get_json(api) or {}).get("jobPostingInfo") or {}
        if info.get("canApply") is False:
            raise PostingClosedError(f"{url}: Workday says it no longer takes applications")
        return None
    html = client.get_text(url)
    if says_closed(html_to_text(html)):
        raise PostingClosedError(f"{url}: the page says it's no longer accepting applications")
    jobs = _from_jsonld(html, url)
    return jobs[0] if jobs else None
