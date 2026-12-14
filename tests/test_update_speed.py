"""Update postings reads hundreds of boards and pages: different sites at once, one site at a time."""
import sqlite3
import threading
import time

import httpx

from app import finder
from app.sources import ats, base
from app.sources.base import make_job as mj


def sjob(ext, url, title="Software Intern"):
    return mj(source="simplify_intern", external_id=ext, title=title, company=f"Co{ext}", location="NY", url=url,
              description="Build things.")


def run(groups, page_fetcher=lambda url, c: None):
    return finder.run_update(client=object(), list_fetcher=lambda c: groups, company_fetcher=lambda u, c: [],
                             page_fetcher=page_fetcher)


class Overlap:
    """Records how many calls per key ran at the same moment."""

    def __init__(self):
        self.lock, self.active, self.most = threading.Lock(), {}, {}

    def __call__(self, key, wait=0.05):
        with self.lock:
            self.active[key] = self.active.get(key, 0) + 1
            self.most[key] = max(self.most.get(key, 0), self.active[key])
            total = sum(self.active.values())
            self.most["*"] = max(self.most.get("*", 0), total)
        time.sleep(wait)
        with self.lock:
            self.active[key] -= 1


def test_boards_on_different_sites_are_read_at_once(tmp_db, monkeypatch):
    seen = Overlap()

    def board(kind, token, c):
        seen(kind)
        return [mj(source=f"{kind}:{token}", external_id="other", title="Other", company=token, location="NY",
                   url=f"https://x/{token}/other")]
    monkeypatch.setattr(ats, "fetch", board)
    jobs = [sjob("1", "https://boards.greenhouse.io/acme/jobs/1"), sjob("2", "https://jobs.lever.co/beta/2"),
            sjob("3", "https://jobs.ashbyhq.com/gamma/3")]
    for j in jobs:
        tmp_db.upsert_job(j)
    rep = run({"simplify_intern": jobs})
    assert seen.most["*"] > 1  # read together
    assert rep["closed"] == 3  # and still closed: none of the boards lists them


def test_boards_on_one_site_are_read_one_at_a_time(tmp_db, monkeypatch):
    seen = Overlap()

    def board(kind, token, c):
        seen(kind)
        return [mj(source=f"{kind}:{token}", external_id="other", title="Other", company=token, location="NY",
                   url=f"https://x/{token}/other")]
    monkeypatch.setattr(ats, "fetch", board)
    jobs = [sjob(str(i), f"https://boards.greenhouse.io/co{i}/jobs/{i}") for i in range(4)]
    for j in jobs:
        tmp_db.upsert_job(j)
    rep = run({"simplify_intern": jobs})
    assert seen.most["greenhouse"] == 1 and rep["closed"] == 4


def test_pages_on_different_sites_are_read_at_once(tmp_db):
    seen = Overlap()
    jobs = [sjob("1", "https://a.example.com/job/1"), sjob("2", "https://b.example.com/job/2"),
            sjob("3", "https://b.example.com/job/3", title="Data Intern")]
    for j in jobs:
        tmp_db.upsert_job(j)

    def page(url, c):
        seen(url.split("/")[2])
        if url.endswith("/3"):
            raise base.PostingClosedError("closed")
        return None
    rep = run({"simplify_intern": jobs}, page_fetcher=page)
    assert seen.most["*"] > 1 and seen.most["b.example.com"] == 1
    assert rep["closed"] == 1 and tmp_db.get_job(tmp_db.job_id_for("simplify_intern", "3"))["closed_at"]
    assert all(tmp_db.get_job(tmp_db.job_id_for("simplify_intern", e))["checked_at"] for e in "123")


def test_client_spaces_one_site_across_threads():
    times = []

    def handler(r):
        times.append(time.monotonic())
        return httpx.Response(200, json={})
    c = base.PoliteClient(transport=httpx.MockTransport(handler), delay=0.2)
    ts = [threading.Thread(target=c.get_json, args=(f"https://x.test/{i}",)) for i in range(3)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    times.sort()
    assert len(times) == 3 and all(b - a >= 0.19 for a, b in zip(times, times[1:]))


def test_update_reuses_one_database_connection(tmp_db, monkeypatch):
    jobs = [sjob(str(i), f"https://a.example.com/job/{i}", title=f"Software Intern {i}") for i in range(200)]
    for j in jobs:
        tmp_db.upsert_job(j)
    calls = []
    real = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: calls.append(1) or real(*a, **k))
    run({"simplify_intern": jobs})
    assert len(calls) < 20


def _clocked(handler, delay=1.0):
    """A client with a fake clock: sleeps advance it, so spacing can be read off exactly."""
    now = [0.0]
    sleeps = []

    def sleep(s):
        sleeps.append(round(s, 3))
        now[0] += s
    c = base.PoliteClient(transport=httpx.MockTransport(handler), delay=delay, sleep=sleep, clock=lambda: now[0])
    return c, sleeps


def test_ats_apis_are_spaced_half_a_second():
    c, sleeps = _clocked(lambda r: httpx.Response(200, json={}))
    c.get_json("https://api.ashbyhq.com/posting-api/job-board/a")
    c.get_json("https://api.ashbyhq.com/posting-api/job-board/b")
    c.get_json("https://other.example.com/a")
    c.get_json("https://other.example.com/b")
    assert sleeps == [0.5, 1.0]


def test_rate_limited_ats_api_slows_to_one_second_and_retries():
    answers = iter([200, 429, 200, 200])
    c, sleeps = _clocked(lambda r: httpx.Response(next(answers), json={}))
    c.get_json("https://boards-api.greenhouse.io/v1/boards/a/jobs")
    c.get_json("https://boards-api.greenhouse.io/v1/boards/b/jobs")  # 429, then retried once
    c.get_json("https://boards-api.greenhouse.io/v1/boards/c/jobs")
    assert sleeps == [0.5, 1.0, 1.0]


def test_rate_limit_honours_retry_after():
    answers = iter([httpx.Response(429, headers={"Retry-After": "5"}), httpx.Response(200, json={})])
    c, sleeps = _clocked(lambda r: next(answers))
    c.get_json("https://api.lever.co/v0/postings/a")
    assert sleeps == [5.0]


def test_rate_limited_twice_fails():
    c, sleeps = _clocked(lambda r: httpx.Response(429))
    try:
        c.get_json("https://api.lever.co/v0/postings/a")
        raised = False
    except base.SourceError as e:
        raised = "429" in str(e)
    assert raised
