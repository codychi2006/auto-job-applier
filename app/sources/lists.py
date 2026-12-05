"""Broad job lists: Simplify (GitHub) and public job-board APIs."""
from datetime import datetime, timezone

from .base import PoliteClient, html_to_text, make_job

SIMPLIFY_REPOS = {"simplify_intern": "Summer2027-Internships", "simplify_newgrad": "New-Grad-Positions"}


def fetch_simplify(c: PoliteClient, repo: str, name: str) -> list[dict]:
    data = c.get_json(f"https://raw.githubusercontent.com/SimplifyJobs/{repo}/dev/.github/scripts/listings.json")
    out = []
    for j in data:
        if not (j.get("active") and j.get("is_visible", True)):
            continue
        meta = [f"Category: {j.get('category', '')}", f"Terms: {', '.join(j.get('terms') or [])}",
                f"Degrees: {', '.join(j.get('degrees') or [])}", f"Sponsorship: {j.get('sponsorship', '')}"]
        posted = j.get("date_posted")
        out.append(make_job(source=name, external_id=j["id"], title=j["title"], company=j["company_name"],
                            location="; ".join(j.get("locations") or []), url=j["url"],
                            description="\n".join(meta),
                            posted_at=datetime.fromtimestamp(posted, timezone.utc).date().isoformat() if posted else None))
    return out


def _remotive(c):
    data = c.get_json("https://remotive.com/api/remote-jobs")
    return [make_job(source="remotive", external_id=j["id"], title=j["title"], company=j["company_name"],
                     location=j.get("candidate_required_location") or "Remote", remote=True, url=j["url"],
                     description=html_to_text(j.get("description", "")), posted_at=(j.get("publication_date") or "")[:10])
            for j in data.get("jobs", [])]


def _arbeitnow(c):
    data = c.get_json("https://www.arbeitnow.com/api/job-board-api")
    return [make_job(source="arbeitnow", external_id=j["slug"], title=j["title"], company=j["company_name"],
                     location=j.get("location", ""), remote=bool(j.get("remote")), url=j["url"],
                     description=html_to_text(j.get("description", "")))
            for j in data.get("data", [])]


def _themuse(c):
    data = c.get_json("https://www.themuse.com/api/public/jobs?page=0")
    return [make_job(source="themuse", external_id=j["id"], title=j["name"], company=(j.get("company") or {}).get("name", ""),
                     location="; ".join(l["name"] for l in j.get("locations") or []),
                     url=(j.get("refs") or {}).get("landing_page", ""), description=html_to_text(j.get("contents", "")),
                     posted_at=(j.get("publication_date") or "")[:10])
            for j in data.get("results", [])]


def _remoteok(c):
    data = c.get_json("https://remoteok.com/api")
    return [make_job(source="remoteok", external_id=j["id"], title=j["position"], company=j.get("company", ""),
                     location=j.get("location") or "Remote", remote=True, url=j["url"], apply_url=j.get("apply_url"),
                     description=html_to_text(j.get("description", "")), posted_at=(j.get("date") or "")[:10])
            for j in data if isinstance(j, dict) and "position" in j]


FETCHERS = {"remotive": _remotive, "arbeitnow": _arbeitnow, "themuse": _themuse, "remoteok": _remoteok}


def fetch_all(c: PoliteClient) -> dict:
    out: dict = {}
    for name, repo in SIMPLIFY_REPOS.items():
        try:
            out[name] = fetch_simplify(c, repo, name)
        except Exception as e:  # one bad source must not stop the rest
            out[name] = e
    for name, fn in FETCHERS.items():
        try:
            out[name] = fn(c)
        except Exception as e:
            out[name] = e
    return out
