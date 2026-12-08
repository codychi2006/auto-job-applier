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
# Feeds that return a source's whole open list, so "not listed" really means "closed".
_COMPLETE_PREFIXES = ("simplify_", "greenhouse:", "lever:", "ashby:", "workable:")
_ATS_PREFIXES = ("greenhouse:", "lever:", "ashby:", "workable:", "smartrecruiters:")


def is_complete_source(source: str) -> bool:
    return str(source).startswith(_COMPLETE_PREFIXES)


def _failed_sources(results: dict) -> set[str]:
    """Sources a failed group might have produced: those must not be closed or re-read this run."""
    from .sources import ats
    failed = set()
    companies = {co["name"]: co["url"] for co in db.list_companies()}
    for name, jobs in results.items():
        if not isinstance(jobs, Exception):
            continue
        failed.add(name)  # list sources are named after their source
        hit = ats.detect(companies.get(name, "")) if name in companies else None
        if hit:
            failed.add(f"{hit[0]}:{hit[1]}")
    return failed


def _reconcile(jobs: list, seen: set, counts: dict, by_source: dict) -> None:
    for job in jobs:
        by_source.setdefault(job["source"], set())
        r = db.update_posting(job["source"], job["external_id"], job)
        if r is None:  # stored under another source (dedup), or new
            row_id = db.find_duplicate(job)
            if row_id is None:
                continue
            if db.reopen(row_id):
                counts["reopened"] += 1
            seen.add(row_id)
            continue
        if r in ("updated", "reopened"):
            counts[r] += 1
        seen.add(db.job_id_for(job["source"], job["external_id"]))


def run_update(client=None, scorer=None, list_fetcher=lists.fetch_all, company_fetcher=careers_page.fetch,
               page_fetcher=careers_page.fetch_one) -> dict:
    """Refresh stored jobs from their sources, close ones no longer listed, then add new ones like Find."""
    from .sources import ats
    from .sources.base import PostingClosedError, is_blocked, url_key
    client = client or PoliteClient()
    results = _collect(client, list_fetcher, company_fetcher)
    counts = {"updated": 0, "closed": 0, "reopened": 0}
    failed = _failed_sources(results)
    seen: set[int] = set()
    by_source: dict[str, set] = {}
    for jobs in results.values():
        if isinstance(jobs, Exception) or not jobs:
            continue  # a failed or empty feed proves nothing about what closed
        _reconcile(jobs, seen, counts, by_source)
    # Jobs whose source wasn't fetched: ATS boards are read once each; pasted links are read one by one.
    rows = [r for r in db.list_jobs(limit=100000)
            if not r["closed_at"] and r["source"] not in by_source and r["source"] not in failed]
    for source in sorted({r["source"] for r in rows if r["source"].startswith(_ATS_PREFIXES)}):
        kind, _, token = source.partition(":")
        try:
            board = ats.fetch(kind, token, client)
        except Exception:
            continue
        if board:
            _reconcile(board, seen, counts, by_source)
    checked = 0
    for row in rows:
        if row["source"] != "pasted" or not row["url"] or is_blocked(row["url"]) or checked >= UNCOVERED_LIMIT:
            continue
        checked += 1
        try:
            found = page_fetcher(row["url"], client)
        except Exception as e:
            if isinstance(e, PostingClosedError) or any(f"HTTP {code}" in str(e) for code in (404, 410)):
                db.close_job(row["id"])
                counts["closed"] += 1
            continue
        if found and url_key(found.get("url")) == url_key(row["url"]):  # never adopt a different posting
            r = db.update_posting(row["source"], row["external_id"], {**found, "url": row["url"]})
            if r in ("updated", "reopened"):
                counts[r] += 1
    for source in by_source:
        if is_complete_source(source) and source not in failed:
            counts["closed"] += db.close_unseen(source, seen)
    report = run_find(client=client, scorer=scorer, results=results)
    return {**counts, "new": report["new"], "per_source": report["per_source"]}
