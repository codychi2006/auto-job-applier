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


def run_find(client=None, scorer=None, list_fetcher=lists.fetch_all,
             company_fetcher=careers_page.fetch) -> dict:
    client = client or PoliteClient()
    profile = db.get_profile()
    results: dict = {}
    for co in db.list_companies():
        try:
            results[co["name"]] = company_fetcher(co["url"], client)
        except Exception as e:
            results[co["name"]] = e
    results.update(list_fetcher(client))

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
