"""Collect jobs from every source, filter by C's profile, dedup and store."""
from . import db, prescore
from .sources import careers_page, lists
from .sources.base import PoliteClient


def _terms(s: str | None) -> list[str]:
    return [t.strip().lower() for t in (s or "").split(",") if t.strip()]


def passes_filters(job: dict, profile: dict) -> bool:
    title = job.get("title", "").lower()
    text = f"{title}\n{job.get('description', '')}".lower()
    location = job.get("location", "").lower()
    remote = bool(job.get("remote"))

    if any(x in title for x in _terms(profile.get("exclude"))):
        return False
    kws = _terms(profile.get("keywords"))
    if kws and not any(k in text for k in kws):
        return False
    if (profile.get("remote_only") or "").strip().lower() in ("yes", "y", "true"):
        return remote
    locs = _terms(profile.get("locations"))
    if locs:
        if remote and "remote" in locs:
            return True
        return any(l in location for l in locs if l != "remote")
    return True


def _collect(client, list_fetcher, company_fetcher) -> dict:
    results: dict = {}
    for co in db.list_companies():
        try:
            results[co["name"]] = company_fetcher(co["url"], client)
        except Exception as e:
            results[co["name"]] = e
    results.update(list_fetcher(client))
    return results


def run_find(client=None, scorer=None, list_fetcher=lists.fetch_all,
             company_fetcher=careers_page.fetch, results=None) -> dict:
    client = client or PoliteClient()
    profile = db.get_profile()
    if results is None:
        results = _collect(client, list_fetcher, company_fetcher)

    report = {"new": 0, "per_source": {}}
    new_ids = []
    for name, jobs in results.items():
        if isinstance(jobs, Exception):
            msg = str(jobs) or jobs.__class__.__name__
            report["per_source"][name] = msg
            db.set_source_status(name, False, msg)
            continue
        added = 0
        for job in jobs:
            if passes_filters(job, profile) and db.upsert_job(job):
                added += 1
                new_ids.append(db.job_id_for(job["source"], job["external_id"]))
        report["per_source"][name] = added
        report["new"] += added
        db.set_source_status(name, True, f"{len(jobs)} listed, {added} new")
    if new_ids:
        prescore.rescore_all()
    if scorer and new_ids:
        scorer(new_ids)
    return report


UNCOVERED_LIMIT = 100


def run_update(client=None, scorer=None, list_fetcher=lists.fetch_all, company_fetcher=careers_page.fetch,
               page_fetcher=careers_page.fetch_one) -> dict:
    """Refresh stored jobs from their sources, close ones no longer listed, then add new ones like Find."""
    from .sources.base import is_blocked
    client = client or PoliteClient()
    results = _collect(client, list_fetcher, company_fetcher)
    counts = {"updated": 0, "closed": 0, "reopened": 0}
    covered: set[str] = set()
    for name, jobs in results.items():
        if isinstance(jobs, Exception) or not jobs:
            continue  # a failed or empty feed proves nothing about what closed
        by_source: dict[str, set] = {}
        for job in jobs:
            by_source.setdefault(job["source"], set()).add(str(job["external_id"]))
            r = db.update_posting(job["source"], job["external_id"], job)
            if r in ("updated", "reopened"):
                counts[r] += 1
        for source, keep in by_source.items():
            covered.add(source)
            counts["closed"] += db.close_jobs(source, keep)
    checked = 0
    for row in db.list_jobs(limit=100000):
        if checked >= UNCOVERED_LIMIT:
            break
        if row["source"] in covered or row["closed_at"] or not row["url"] or is_blocked(row["url"]):
            continue
        checked += 1
        try:
            found = page_fetcher(row["url"], client)
        except Exception as e:
            if any(f"HTTP {code}" in str(e) for code in (404, 410)):
                db.close_job(row["id"])
                counts["closed"] += 1
            continue
        if found:
            r = db.update_posting(row["source"], row["external_id"], {**found, "url": row["url"]})
            if r in ("updated", "reopened"):
                counts[r] += 1
    report = run_find(client=client, scorer=scorer, results=results)
    return {**counts, "new": report["new"], "per_source": report["per_source"]}
