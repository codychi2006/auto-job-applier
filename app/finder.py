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


UNCOVERED_LIMIT = 150  # job pages read per run; the rest are read first next time
# Feeds that return a source's whole open list, so "not listed" really means "closed".
_COMPLETE_PREFIXES = ("simplify_", "greenhouse:", "lever:", "ashby:", "workable:")
# ATS boards that list every open job of a company: listed there means open, missing means closed.
_BOARD_PREFIXES = ("greenhouse:", "lever:", "ashby:", "workable:")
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


def _reconcile(jobs: list, seen: set, counts: dict, by_source: dict, confirmed: set) -> None:
    for job in jobs:
        by_source.setdefault(job["source"], set())
        r = db.update_posting(job["source"], job["external_id"], job)
        if r is None:  # stored under another source (dedup), or new
            row_id = db.find_duplicate(job)
            if row_id is None:
                continue
            if db.reopen(row_id):
                counts["reopened"] += 1
        else:
            if r in ("updated", "reopened"):
                counts[r] += 1
            row_id = db.job_id_for(job["source"], job["external_id"])
        seen.add(row_id)
        if is_board(job["source"]):  # the company's own board lists it: it's open
            confirmed.add(row_id)


def is_board(source: str) -> bool:
    return str(source).startswith(_BOARD_PREFIXES)


def _board_of(row) -> tuple[str, str] | None:
    """The ATS board that lists this job: its own source, or the board its link points to."""
    from .sources import ats
    kind, _, token = str(row["source"]).partition(":")
    if str(row["source"]).startswith(_ATS_PREFIXES):
        return kind, token
    hit = ats.detect(row["url"] or "")
    return hit if hit and f"{hit[0]}:" in _BOARD_PREFIXES else None


def _on_complete_board(row) -> bool:
    hit = _board_of(row)
    return bool(hit) and is_board(f"{hit[0]}:")


def _on_board(row, board: list) -> bool:
    from .sources.base import url_key
    key, url = url_key(row["url"]), row["url"] or ""
    return any((j.get("external_id") and j["external_id"] in url) or (key and url_key(j.get("url")) == key)
               for j in board)


def _open_rows() -> list:
    return [r for r in db.list_jobs(limit=100000, show_closed=True) if not r["closed_at"]]


def run_update(client=None, scorer=None, list_fetcher=lists.fetch_all, company_fetcher=careers_page.fetch,
               page_fetcher=careers_page.fetch_one) -> dict:
    """Refresh stored jobs from their sources, close ones no longer open, then add new ones like Find.

    A job is open only if its company's own ATS board lists it. Anything else (Simplify and the other
    lists keep listing jobs that already closed) is checked against its board, or its own page is read."""
    from .sources import ats
    from .sources.base import PostingClosedError, is_blocked, url_key
    client = client or PoliteClient()
    results = _collect(client, list_fetcher, company_fetcher)
    counts = {"updated": 0, "closed": 0, "reopened": 0}
    failed = _failed_sources(results)
    seen: set[int] = set()
    confirmed: set[int] = set()
    by_source: dict[str, set] = {}
    boards: dict[str, list] = {}
    for jobs in results.values():
        if isinstance(jobs, Exception) or not jobs:
            continue  # a failed or empty feed proves nothing about what closed
        _reconcile(jobs, seen, counts, by_source, confirmed)
        for j in jobs:
            if is_board(j["source"]):
                boards.setdefault(j["source"], []).append(j)
    # Jobs no board confirmed: read each board they point to once, and close those it no longer lists.
    groups: dict[tuple, list] = {}
    for row in _open_rows():
        if row["id"] not in confirmed and row["source"] not in failed:
            hit = _board_of(row)
            if hit and f"{hit[0]}:{hit[1]}" not in failed:
                groups.setdefault(hit, []).append(row)
    for (kind, token), rows in sorted(groups.items()):
        source = f"{kind}:{token}"
        if source not in boards:
            try:
                board = ats.fetch(kind, token, client)
            except Exception:
                continue
            if not board:
                continue
            _reconcile(board, seen, counts, by_source, confirmed)
            boards[source] = board
        if not is_board(source):
            continue  # e.g. SmartRecruiters: the feed is paged, so missing from it proves nothing
        for row in rows:
            if row["id"] not in confirmed and row["source"] != source and not _on_board(row, boards[source]):
                db.close_job(row["id"])  # its own source closes below, and reopens if listed again
                counts["closed"] += 1
    for source in by_source:
        if is_complete_source(source) and source not in failed:
            counts["closed"] += db.close_unseen(source, seen)
    # Everything else still open: read its page, least recently read first.
    rows = [r for r in _open_rows()
            if r["id"] not in confirmed and r["source"] not in failed and r["url"] and not is_blocked(r["url"])
            and r["status"] not in db.APPLIED_STATUSES and not _on_complete_board(r)]
    rows.sort(key=lambda r: (r["checked_at"] or "", r["id"]))
    for row in rows[:UNCOVERED_LIMIT]:
        db.update_job(row["id"], checked_at=db.now())
        try:
            found = page_fetcher(row["url"], client)
        except Exception as e:
            if isinstance(e, PostingClosedError) or any(f"HTTP {code}" in str(e) for code in (404, 410)):
                db.close_job(row["id"])
                counts["closed"] += 1
            continue
        if row["source"] == "pasted" and found and url_key(found.get("url")) == url_key(row["url"]):
            # never adopt a different posting
            r = db.update_posting(row["source"], row["external_id"], {**found, "url": row["url"]})
            if r in ("updated", "reopened"):
                counts[r] += 1
    report = run_find(client=client, scorer=scorer, results=results)
    return {**counts, "new": report["new"], "per_source": report["per_source"]}
