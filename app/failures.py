"""Failed runs, kept so Diagnose and fix can look into them (see docs/superpowers/specs/*auto-fix-failed-runs*).

capture() stores one row in `failures` and an evidence folder (data/failures/<id>/): the job's trace lines for this
run, the page's HTML when the tab was still open, and the failure message. The evidence stays on this computer;
autofix redacts it before Claude reads it. Nothing here may break a run: capture() swallows its own errors.
"""
import hashlib
import json
import re
import shutil
import time
from pathlib import Path

from . import db, trace
from .config import data_dir

STATUSES = ("new", "waiting", "diagnosing", "not_a_bug", "unsure", "fix_ready", "merged", "live", "couldnt_fix")
ON_CAPTURE: list = []  # called with the new id after a run's own failure (autofix registers its automatic mode)


def evidence_dir(fid: int) -> Path:
    return data_dir() / "failures" / str(fid)


def _norm(message: str) -> str:
    m = re.sub(r"“[^”]*”|\"[^\"]*\"", "…", message or "")
    m = re.sub(r"\d+", "#", m)
    return " ".join(m.split()).lower()


def signature(host: str, fingerprint: str, message: str) -> str:
    """Two failures with the same signature are the same problem: same site, same page layout, same message."""
    key = f"{host or ''}|{fingerprint or ''}|{_norm(message)}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _prefix(text: str) -> str:
    return text.split("{}")[0][:60]


def _not_bug_prefixes() -> tuple:
    from . import runner
    return tuple(_prefix(t) for t in (runner.SITE_BLOCKED, runner.POSTING_CLOSED, runner.CAPTCHA_TIMEOUT,
                                      runner.SIGNED_OUT, runner.EMAIL_TROUBLE))


def not_a_bug_message(message: str) -> bool:
    """A stop the runner already explains (blocked site, closed posting, CAPTCHA, signed out, email, usage limit):
    automatic mode leaves these alone. C can still press Diagnose and fix."""
    m = message or ""
    return m.startswith(_not_bug_prefixes()) or "usage limit" in m.lower()


def job_trace(job_id: int) -> list[str]:
    """trace.log lines for this job's last run: from its last `open` on, the job's own lines plus lines with no job
    (worker errors) between the first and last of them."""
    p = trace.path()
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rows.append((line, json.loads(line)))
        except ValueError:
            continue
    start = 0
    for i, (_, d) in enumerate(rows):
        if d.get("job") == job_id and d.get("event") == "open":
            start = i
    mine = [i for i in range(start, len(rows)) if rows[i][1].get("job") == job_id]
    if not mine:
        return []
    return [rows[i][0] for i in range(mine[0], mine[-1] + 1)
            if rows[i][1].get("job") == job_id or "job" not in rows[i][1]]


def capture(job_id: int, message: str, *, host: str = "", fingerprint: str = "", html: str | None = None,
            note: str = "", auto: bool = False) -> int | None:
    """Keep this failure and its evidence. auto: the run failed by itself (automatic mode may start on it).
    Returns the failure's id, or None when it couldn't be kept."""
    try:
        job = db.get_job(job_id)
        url = (dict(job).get("apply_url") or dict(job).get("url") or "") if job else ""
        sig = signature(host, fingerprint, message)
        with db.db() as c:
            fid = c.execute("INSERT INTO failures(job_id, at, host, fingerprint, message, note, signature, auto, "
                            "status, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (job_id, db.now(), host, fingerprint, message or "", note or "", sig, int(auto), "new",
                             db.now())).lastrowid
        d = evidence_dir(fid)
        d.mkdir(parents=True, exist_ok=True)
        (d / "trace.jsonl").write_text("\n".join(job_trace(job_id)) + "\n", encoding="utf-8")
        if html:
            (d / "page.html").write_text(html, encoding="utf-8")
        (d / "failure.json").write_text(json.dumps(
            {"message": message or "", "note": note or "", "url": trace.clean_url(url), "host": host,
             "fingerprint": fingerprint}, ensure_ascii=False, indent=1), encoding="utf-8")
        trace.log("failure.captured", job=job_id, failure=fid, sig=sig)
    except Exception:
        return None
    if auto:
        for hook in list(ON_CAPTURE):
            try:
                hook(fid)
            except Exception:
                pass
    return fid


def get(fid: int) -> dict | None:
    with db.db() as c:
        r = c.execute("SELECT * FROM failures WHERE id=?", (fid,)).fetchone()
    return dict(r) if r else None


def latest_for_job(job_id: int) -> dict | None:
    with db.db() as c:
        r = c.execute("SELECT * FROM failures WHERE job_id=? ORDER BY id DESC LIMIT 1", (job_id,)).fetchone()
    return dict(r) if r else None


def list_all(limit: int = 200) -> list[dict]:
    with db.db() as c:
        return [dict(r) for r in c.execute(
            "SELECT f.*, j.title, j.company, j.status AS job_status FROM failures f LEFT JOIN jobs j ON j.id=f.job_id "
            "ORDER BY f.id DESC LIMIT ?", (limit,))]


def set_status(fid: int, status: str, **fields) -> None:
    assert status in STATUSES, status
    cols = {"status": status, "updated_at": db.now(), **fields}
    with db.db() as c:
        c.execute(f"UPDATE failures SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?", (*cols.values(), fid))


def diagnosed(sig: str) -> bool:
    """A diagnosis of this signature was already started (whatever it found)."""
    with db.db() as c:
        return c.execute("SELECT 1 FROM failures WHERE signature=? AND status!='new' LIMIT 1", (sig,)).fetchone() \
            is not None


def prune_evidence(days: int = 30, now: float | None = None) -> None:
    """Evidence older than `days` is deleted (the row stays)."""
    root = data_dir() / "failures"
    if not root.exists():
        return
    cutoff = (now or time.time()) - days * 86400
    for d in root.iterdir():
        try:
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass
