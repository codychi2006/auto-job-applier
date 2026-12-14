"""Fit cutoffs fitted to C's own Strong / Maybe / Poor calls.

Claude's fit scores rank jobs well but sit away from the prompt's own bands, so jobs C calls strong often
land in maybe. This picks the two cutoffs that agree best with C's calls, and says how well they would do on jobs
they were not fitted on (k-fold cross-validation), so the number quoted is not the in-sample one. No AI here.
"""
from . import EvalError
from .metrics import LABELS, PROMPT_CUTS, fit_metrics

MIN_ROWS = 15


def _scored(rows):
    return [r for r in rows if r.get("score") is not None]


def fit_cutoffs(rows: list[dict]) -> tuple[int, int]:
    """(strong, maybe) with the most agreement; ties go to fewest far misses, then the middle of the tied range."""
    rows = _scored(rows)
    best, tied = None, []
    for strong in range(1, 101):
        for maybe in range(0, strong):
            m = fit_metrics(rows, (strong, maybe))
            key = (m["agreement"] or 0, -m["far_misses"])
            if best is None or key > best:
                best, tied = key, [(strong, maybe)]
            elif key == best:
                tied.append((strong, maybe))
    strongs = sorted({s for s, _ in tied})
    strong = strongs[len(strongs) // 2]
    maybes = sorted(m for s, m in tied if s == strong)
    return strong, maybes[len(maybes) // 2]


def cross_validate(rows: list[dict], k: int = 5) -> float:
    """Agreement on held-out jobs: fold i is every k-th job by job id; cutoffs are fitted on the other folds."""
    rows = sorted(_scored(rows), key=lambda r: r["job_id"])
    hits = 0
    for i in range(k):
        test = rows[i::k]
        train = [r for j, r in enumerate(rows) if j % k != i]
        if not test:
            continue
        cuts = fit_cutoffs(train)
        m = fit_metrics(test, cuts)
        hits += round(m["agreement"] * m["scored"])
    return hits / len(rows) if rows else 0.0


def calibrate(run: dict) -> dict:
    rows = _scored(run.get("rows") or [])
    if len(rows) < MIN_ROWS:
        raise EvalError(f"Only {len(rows)} scored jobs in the last fit run: rate at least {MIN_ROWS} on the Rate "
                        "jobs page and run the fit eval again.")
    missing = [lab for lab in LABELS if not any(r["label"] == lab for r in rows)]
    if missing:
        raise EvalError(f"No jobs you called {' or '.join(missing)} in the last fit run: rate some, then run the fit "
                        "eval again.")
    strong, maybe = fit_cutoffs(rows)
    return {"strong": strong, "maybe": maybe, "from_run": run.get("at"), "prompt": run.get("prompt"),
            "job_ids": sorted(r["job_id"] for r in rows),
            "before": fit_metrics(rows, PROMPT_CUTS), "in_sample": fit_metrics(rows, (strong, maybe)),
            "cv_agreement": cross_validate(rows)}


def held_out(rows: list[dict], cal: dict | None, cuts: tuple[int, int] | None = None) -> dict | None:
    """Metrics for jobs rated after calibration (not among the jobs the cutoffs were fitted on), under cuts
    (default: the calibration's own)."""
    if not cal:
        return None
    seen = set(cal.get("job_ids") or [])
    new = [r for r in rows if r["job_id"] not in seen]
    return fit_metrics(new, cuts or (int(cal["strong"]), int(cal["maybe"]))) if new else None
