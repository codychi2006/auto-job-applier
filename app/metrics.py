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
