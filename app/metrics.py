"""What Claude costs and how the app does: one row per Claude call, one row per application, and their summary.

Everything stays in the local database. Nothing here may break the app: every write swallows its own errors.
"""
import hashlib
import json
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from . import db

# USD per 1M tokens: (input, output, cache read). Writing to the cache costs 1.25x input.
PRICES = {
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    "claude-fable-5-2": (8.0, 40.0, 0.20),
}
CACHE_WRITE = 1.25


def cost_usd(model: str, input_tokens: int, output_tokens: int, cache_write: int = 0, cache_read: int = 0):
    """Estimated API cost of one call, or None for a model without a known price."""
    p = PRICES.get(model or "")
    if p is None:
        return None
    inp, out, read = p
    return ((input_tokens or 0) * inp + (output_tokens or 0) * out + (cache_write or 0) * inp * CACHE_WRITE
            + (cache_read or 0) * read) / 1_000_000


def prompt_text(instructions: str, guidance: str, output_format) -> str:
    try:
        schema = json.dumps(output_format.model_json_schema(), sort_keys=True)
    except Exception:
        schema = getattr(output_format, "__name__", str(output_format))
    return f"{instructions}\n{guidance}\n{schema}"


def prompt_version(instructions: str, guidance: str, output_format) -> str:
    """A short fingerprint of the prompt and its answer format: editing either makes a new version."""
    return hashlib.sha256(prompt_text(instructions, guidance, output_format).encode("utf-8")).hexdigest()[:8]


# ---- which job a call is for ----
_tag = threading.local()


def current_job():
    return getattr(_tag, "job", None)


@contextmanager
def for_job(job_id):
    prev = current_job()
    _tag.job = job_id
    try:
        yield
    finally:
        _tag.job = prev


def with_job(job_id, fn):
    def run(*args, **kw):
        with for_job(job_id):
            return fn(*args, **kw)
    return run


# ---- call log ----
def _n(usage, name) -> int:
    v = getattr(usage, name, None) if usage is not None else None
    if v is None and isinstance(usage, dict):
        v = usage.get(name)
    return int(v) if isinstance(v, (int, float)) else 0


def log_call(*, purpose, model, backend, version, prompt_text, usage=None, cost=None, latency_ms, ok, error=None):
    try:
        tin, tout = _n(usage, "input_tokens"), _n(usage, "output_tokens")
        cw, cr = _n(usage, "cache_creation_input_tokens"), _n(usage, "cache_read_input_tokens")
        if cost is None and usage is not None:
            cost = cost_usd(model, tin, tout, cw, cr)
        with db.db() as c:
            c.execute("INSERT OR IGNORE INTO prompt_versions(version, purpose, text, first_seen) VALUES(?,?,?,?)",
                      (version, purpose, prompt_text, db.now()))
            c.execute("INSERT INTO ai_calls(at, purpose, model, backend, prompt_version, job_id, input_tokens, "
                      "output_tokens, cache_write_tokens, cache_read_tokens, cost_usd, latency_ms, ok, error) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (db.now(), purpose, model, backend, version, current_job(), tin, tout, cw, cr, cost,
                       int(latency_ms or 0), 1 if ok else 0, (error or None) and str(error)[:300]))
    except Exception:
        pass


# ---- application runs ----
FINISHED = {"done": None, "error": "failed", "manual": "manual", "dropped": "dropped"}
_runs: dict[tuple, dict] = {}  # (database, job id) -> {"row": run row id, "since": when Review started, "outcome": ...}
_runs_lock = threading.Lock()


def _now() -> float:
    return time.time()


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


def on_state(slot, old, new) -> None:
    """A Slot changed state: keep its application's row up to date. One row per job while the app runs: a job
    that stopped and is continued or tried again stays the same application."""
    try:
        _on_state(slot, old, new)
    except Exception:
        pass


def _on_state(slot, old, new):
    if new == "queued":
        return
    now, job = _now(), slot.job_id
    key = (str(db.db_path()), job)  # each database (each test) keeps its own runs
    with _runs_lock, db.db() as c:
        run = _runs.get(key)
        if run is None or run["outcome"] in ("ready_for_you", "submitted_by_app") and new not in FINISHED:
            cur = c.execute("INSERT INTO app_runs(job_id, started_at, review_s) VALUES(?,?,0)", (job, _iso(now)))
            run = _runs[key] = {"row": cur.lastrowid, "since": None, "outcome": None}
        elif run["outcome"] is not None and new not in FINISHED:  # continued after it stopped
            c.execute("UPDATE app_runs SET outcome=NULL, finished_at=NULL WHERE id=?", (run["row"],))
            run["outcome"] = None
        if run["since"] is not None and new != "ready":  # left Review
            c.execute("UPDATE app_runs SET review_s=review_s+? WHERE id=?", (now - run["since"], run["row"]))
            run["since"] = None
        if new == "ready":
            if run["since"] is None:
                run["since"] = now
            c.execute("UPDATE app_runs SET ready_at=COALESCE(ready_at, ?) WHERE id=?", (_iso(now), run["row"]))
        if new in FINISHED:
            outcome = FINISHED[new] or ("submitted_by_app" if getattr(slot, "submitted", False) else "ready_for_you")
            run["outcome"] = outcome
            c.execute("UPDATE app_runs SET outcome=?, finished_at=?, pages=?, auto_pages=? WHERE id=?",
                      (outcome, _iso(now), getattr(slot, "page", None), len(getattr(slot, "auto_pages", []) or []),
                       run["row"]))


def last_outcome(job_id):
    """How the job's latest application run ended (None while it runs or when it never ran)."""
    with db.db() as c:
        r = c.execute("SELECT outcome FROM app_runs WHERE job_id=? ORDER BY id DESC LIMIT 1", (job_id,)).fetchone()
    return r["outcome"] if r else None


def mark_failed(job_id) -> bool:
    """C says the job's latest run went wrong (e.g. it was marked done on the posting page): count it as stopped,
    not as reaching Submit. The next try of the job is a new run. False when the job never ran."""
    with _runs_lock, db.db() as c:
        r = c.execute("SELECT id, finished_at FROM app_runs WHERE job_id=? ORDER BY id DESC LIMIT 1",
                      (job_id,)).fetchone()
        if r is None:
            return False
        c.execute("UPDATE app_runs SET outcome='failed', finished_at=? WHERE id=?",
                  (r["finished_at"] or _iso(_now()), r["id"]))
        _runs.pop((str(db.db_path()), job_id), None)
    return True


# ---- summary for the Stats page ----
def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def _pct(xs, q):
    xs = sorted(x for x in xs if x is not None)
    return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else None


def _rate(a, b):
    return a / b if b else None


def _group(calls, key):
    out = {}
    for r in calls:
        out.setdefault(key(r), []).append(r)
    rows = []
    for k, rs in out.items():
        n = len(rs)
        rows.append({"key": k, "calls": n, "failures": sum(1 for r in rs if not r["ok"]),
                     "cost": sum(r["cost_usd"] or 0 for r in rs),
                     "avg_cost": sum(r["cost_usd"] or 0 for r in rs) / n,
                     "avg_in": sum(r["input_tokens"] or 0 for r in rs) / n,
                     "avg_out": sum(r["output_tokens"] or 0 for r in rs) / n,
                     "median_ms": _median([r["latency_ms"] for r in rs])})
    return sorted(rows, key=lambda r: -r["cost"])


def summary(days):
    """Totals for the last `days` days (None: all time)."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds") if days else ""
    with db.db() as c:
        calls = [dict(r) for r in c.execute("SELECT * FROM ai_calls WHERE at >= ?", (since,))]
        runs = [dict(r) for r in c.execute("SELECT * FROM app_runs WHERE started_at >= ?", (since,))]
        acts = {r["action"]: r["n"] for r in c.execute(
            "SELECT action, COUNT(*) n FROM question_log WHERE at >= ? GROUP BY action", (since,))}
        marks = ",".join("?" for _ in db.APPLIED_STATUSES)
        statuses = {r["status"]: r["n"] for r in c.execute(
            f"SELECT status, COUNT(*) n FROM jobs WHERE status IN ({marks}) AND COALESCE(applied_at, found_at, '') >= ? "
            "GROUP BY status", (*db.APPLIED_STATUSES, since))}
    tagged = [r for r in calls if r["job_id"] is not None]
    failures = sum(1 for r in calls if not r["ok"])
    by_purpose = [{**g, "purpose": g.pop("key")} for g in _group(calls, lambda r: r["purpose"])]
    by_version = [{**g, "purpose": g["key"][0], "version": g.pop("key")[1]}
                  for g in _group(calls, lambda r: (r["purpose"], r["prompt_version"]))]
    for v in by_version:
        v["first_seen"] = _first_seen(v["version"])

    def minutes(r):
        if not r["finished_at"]:
            return None
        return (datetime.fromisoformat(r["finished_at"]) - datetime.fromisoformat(r["started_at"])).total_seconds() / 60

    reached = [r for r in runs if r["outcome"] in ("submitted_by_app", "ready_for_you")]
    applied = sum(statuses.values())
    changed, confirmed = acts.get("changed", 0), acts.get("confirmed", 0)
    med_review = _median([r["review_s"] for r in runs])
    return {
        "ai": {"calls": len(calls), "failures": failures, "failure_rate": _rate(failures, len(calls)),
               "cost": sum(r["cost_usd"] or 0 for r in calls),
               "cost_per_app": _rate(sum(r["cost_usd"] or 0 for r in tagged), len({r["job_id"] for r in tagged})),
               "median_ms": _median([r["latency_ms"] for r in calls]), "p90_ms": _pct([r["latency_ms"] for r in calls], .9),
               "tokens_in": sum(r["input_tokens"] or 0 for r in calls),
               "tokens_out": sum(r["output_tokens"] or 0 for r in calls),
               "cache_read": sum(r["cache_read_tokens"] or 0 for r in calls)},
        "by_purpose": by_purpose, "by_version": by_version,
        "apps": {"started": len(runs), "reached_submit": len(reached),
                 "by_app": sum(1 for r in runs if r["outcome"] == "submitted_by_app"),
                 "failed": sum(1 for r in runs if r["outcome"] in ("failed", "manual")),
                 "median_min": _median([minutes(r) for r in reached]),
                 "median_review_min": None if med_review is None else med_review / 60},
        "answers": {"changed": changed, "confirmed": confirmed, "auto": acts.get("auto", 0), "new": acts.get("new", 0),
                    "changed_share": _rate(changed, changed + confirmed)},
        "responses": {"applied": applied, **{s: statuses.get(s, 0) for s in ("interviewing", "offer", "rejected")},
                      "interview_rate": _rate(statuses.get("interviewing", 0) + statuses.get("offer", 0), applied)},
    }


def _first_seen(version):
    with db.db() as c:
        r = c.execute("SELECT first_seen FROM prompt_versions WHERE version=?", (version,)).fetchone()
    return r["first_seen"] if r else None
