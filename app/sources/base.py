"""Shared helpers for job sources: normalization, blocking rules and a polite HTTP client."""
import hashlib
import html
import json
import re
import threading
import time
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from ..config import BLOCKED_DOMAINS, HOST_DELAY, HTTP_TIMEOUT, USER_AGENT

# A Job is a plain dict with keys:
# source, external_id, title, company, location, remote, url, apply_url, description, posted_at


class SourceError(Exception):
    pass


class BlockedDomainError(SourceError):
    pass


class PostingClosedError(SourceError):
    """The job's page loaded, but says it no longer takes applications."""


_NOUN = r"(?:job|position|role|posting|opening|requisition|vacancy|listing)"
_CLOSED_RE = re.compile(
    r"no longer (?:accepting|taking|receiving) applications"
    rf"|{_NOUN}(?: posting| listing| opening)? (?:is|has been) no longer (?:available|open|active)"
    rf"|{_NOUN}(?: posting| listing| opening)? (?:you are|you're) (?:trying to apply for|looking for) "
    r"(?:has been filled|is no longer available|has (?:expired|closed))"
    rf"|{_NOUN}(?: posting| listing| opening)? (?:has|have) (?:been filled|expired|closed|been closed|been removed)"
    rf"|{_NOUN}(?: posting| listing| opening)? is (?:closed|expired|filled)\b"
    r"|applications (?:are|have) (?:now )?closed",
    re.I)


_BLOCKED_RE = re.compile(
    r"you don'?t have permission to access .{0,200} on this server"  # Akamai (Tesla)
    r"|sorry, you have been blocked"                                  # Cloudflare
    r"|request unsuccessful\. incapsula"                               # Imperva
    r"|^\s*access denied\s*$", re.I | re.M)


def says_blocked(text: str | None) -> bool:
    """A short page that says the site refused this browser (a bot wall), not the job page."""
    return bool(text) and len(text) < 3000 and bool(_BLOCKED_RE.search(text))


def says_closed(text: str | None) -> bool:
    """Page text that says the posting no longer takes applications."""
    return bool(text) and bool(_CLOSED_RE.search(re.sub(r"\s+", " ", text)))


_STOP = {"inc", "llc", "corp", "corporation", "ltd", "the", "co"}


def _norm(s: str) -> str:
    words = re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower()).split()
    return " ".join(w for w in words if w not in _STOP)


def fingerprint(company: str, title: str, location: str) -> str:
    key = "|".join(_norm(x) for x in (company, title, location))
    return hashlib.sha1(key.encode()).hexdigest()


def is_blocked(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in BLOCKED_DOMAINS)


def url_key(url: str | None) -> str | None:
    """Comparable form of a job URL: host without www, path without trailing slash, no query/fragment."""
    if not url:
        return None
    p = urlparse(url)
    host = (p.hostname or "").lower().removeprefix("www.")
    if not host:
        return None
    return f"{host}{p.path.rstrip('/')}"


def html_to_text(raw: str) -> str:
    if not raw:
        return ""
    soup = BeautifulSoup(html.unescape(raw), "html.parser")
    return re.sub(r"\n{3,}", "\n\n", soup.get_text("\n")).strip()


def make_job(**kw) -> dict:
    job = {"source": "", "external_id": "", "title": "", "company": "", "location": "",
           "remote": False, "url": "", "apply_url": None, "description": "", "posted_at": None}
    job.update(kw)
    job["external_id"] = str(job["external_id"])
    job["title"] = (job["title"] or "").strip()
    job["location"] = (job["location"] or "").strip()
    if not job["remote"] and "remote" in job["location"].lower():
        job["remote"] = True
    job["fingerprint"] = fingerprint(job["company"], job["title"], job["location"])
    job.setdefault("url_key", url_key(job["url"]))
    return job


class PoliteClient:
    """httpx wrapper: one host at a time, spaced by `delay` seconds, never touches blocked domains.

    Safe to share between threads: requests to one host wait their turn, other hosts go at once."""

    def __init__(self, transport=None, delay: float = HOST_DELAY, sleep=time.sleep, clock=time.monotonic):
        self._http = httpx.Client(timeout=HTTP_TIMEOUT, follow_redirects=True, transport=transport,
                                  headers={"User-Agent": USER_AGENT},
                                  event_hooks={"request": [self._refuse_blocked]})
        self._delay, self._sleep, self._clock = delay, sleep, clock
        self._last: dict[str, float] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._locks_lock = threading.Lock()

    def _host_lock(self, host: str) -> threading.Lock:
        with self._locks_lock:
            return self._locks.setdefault(host, threading.Lock())

    @staticmethod
    def _refuse_blocked(request: httpx.Request) -> None:
        # Runs for every request, including redirects, so a redirect can't reach a blocked site.
        if is_blocked(str(request.url)):
            raise BlockedDomainError(f"Not fetching {request.url.host}: that site forbids automated access")

    def _get(self, url: str) -> httpx.Response:
        if is_blocked(url):
            raise BlockedDomainError(f"Not fetching {urlparse(url).hostname}: that site forbids automated access")
        host = urlparse(url).hostname or ""
        with self._host_lock(host):
            if host in self._last:
                wait = self._delay - (self._clock() - self._last[host])
                if wait > 0:
                    self._sleep(wait)
            try:
                resp = self._http.get(url)
            except httpx.HTTPError as e:
                raise SourceError(f"{host}: {e.__class__.__name__}") from e
            finally:
                self._last[host] = self._clock()
        if resp.status_code >= 400:
            raise SourceError(f"{host}: HTTP {resp.status_code}")
        return resp

    def get_text(self, url: str) -> str:
        return self._get(url).text

    def get_json(self, url: str):
        resp = self._get(url)
        try:
            return resp.json()
        except (json.JSONDecodeError, ValueError) as e:
            raise SourceError(f"{urlparse(url).hostname}: response was not JSON") from e
