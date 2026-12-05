"""Applicant-tracking-system job feeds (public, documented JSON endpoints)."""
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from .base import PoliteClient, html_to_text, make_job

_PATTERNS = [
    ("greenhouse", r"^(?:boards|job-boards)\.greenhouse\.io$"),
    ("lever", r"^jobs\.lever\.co$"),
    ("ashby", r"^jobs\.ashbyhq\.com$"),
    ("workable", r"^apply\.workable\.com$"),
    ("smartrecruiters", r"^(?:jobs|careers)\.smartrecruiters\.com$"),
]


def detect(url: str) -> tuple[str, str] | None:
    p = urlparse(url)
    parts = [x for x in p.path.split("/") if x]
    if not parts:
        return None
    for ats, pat in _PATTERNS:
        if re.match(pat, (p.hostname or "").lower()):
            if parts[0] in ("embed", "j", "api"):
                return None
            return ats, parts[0]
    return None


def _ms(ts):
    return datetime.fromtimestamp(ts / 1000, timezone.utc).date().isoformat() if ts else None


def _greenhouse(token, c):
    data = c.get_json(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true")
    return [make_job(source=f"greenhouse:{token}", external_id=j["id"], title=j["title"],
                     company=j.get("company_name") or token, location=(j.get("location") or {}).get("name", ""),
                     url=j["absolute_url"], description=html_to_text(j.get("content", "")),
                     posted_at=(j.get("updated_at") or "")[:10] or None)
            for j in data.get("jobs", [])]


def _lever(token, c):
    data = c.get_json(f"https://api.lever.co/v0/postings/{token}?mode=json")
    return [make_job(source=f"lever:{token}", external_id=j["id"], title=j["text"], company=token,
                     location=(j.get("categories") or {}).get("location", ""),
                     remote=j.get("workplaceType") == "remote", url=j["hostedUrl"], apply_url=j.get("applyUrl"),
                     description=j.get("descriptionPlain") or html_to_text(j.get("description", "")),
                     posted_at=_ms(j.get("createdAt")))
            for j in data]


def _ashby(token, c):
    data = c.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{token}")
    return [make_job(source=f"ashby:{token}", external_id=j["id"], title=j["title"], company=token,
                     location=j.get("location", ""), remote=bool(j.get("isRemote")), url=j["jobUrl"],
                     apply_url=j.get("applyUrl"),
                     description=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", "")),
                     posted_at=(j.get("publishedAt") or "")[:10] or None)
            for j in data.get("jobs", []) if j.get("isListed", True)]


def _workable(token, c):
    data = c.get_json(f"https://apply.workable.com/api/v1/widget/accounts/{token}")
    company = data.get("name") or token
    return [make_job(source=f"workable:{token}", external_id=j["shortcode"], title=j["title"], company=company,
                     location=", ".join(x for x in (j.get("city"), j.get("state"), j.get("country")) if x),
                     remote=bool(j.get("telecommuting")), url=j["url"], apply_url=j.get("application_url"),
                     description=html_to_text(j.get("description", "")), posted_at=j.get("published_on"))
            for j in data.get("jobs", [])]


def _smartrecruiters(token, c):
    data = c.get_json(f"https://api.smartrecruiters.com/v1/companies/{token}/postings")
    out = []
    for j in data.get("content", []):
        loc = j.get("location") or {}
        out.append(make_job(source=f"smartrecruiters:{token}", external_id=j["id"], title=j["name"],
                            company=(j.get("company") or {}).get("name") or token,
                            location=", ".join(x for x in (loc.get("city"), loc.get("region")) if x),
                            remote=bool(loc.get("remote")), url=f"https://jobs.smartrecruiters.com/{token}/{j['id']}",
                            description="", posted_at=(j.get("releasedDate") or "")[:10] or None))
    return out


FETCHERS = {"greenhouse": _greenhouse, "lever": _lever, "ashby": _ashby,
            "workable": _workable, "smartrecruiters": _smartrecruiters}


def fetch(ats: str, token: str, client: PoliteClient) -> list[dict]:
    return FETCHERS[ats](token, client)
