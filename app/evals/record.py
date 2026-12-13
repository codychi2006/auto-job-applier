"""Saved eval runs: what was run (model, prompt fingerprint, commit), how long it took, what it cost in tokens."""
import hashlib
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from ..config import ROOT, data_dir


class Recorder:
    """Wraps a client with the `beta.messages.parse` surface; counts calls, seconds and tokens."""

    def __init__(self, client):
        self.client = client
        self.calls = 0
        self.seconds = 0.0
        self.input_tokens = 0
        self.output_tokens = 0
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self._parse))

    def _parse(self, **kw):
        start = time.monotonic()
        try:
            resp = self.client.beta.messages.parse(**kw)
        finally:
            self.calls += 1
            self.seconds += time.monotonic() - start
        usage = getattr(resp, "usage", None)
        self.input_tokens += int(getattr(usage, "input_tokens", 0) or 0)
        self.output_tokens += int(getattr(usage, "output_tokens", 0) or 0)
        return resp

    def usage(self) -> dict:
        return {"calls": self.calls, "seconds": round(self.seconds, 1), "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens}


def fingerprint(*texts: str) -> str:
    return hashlib.sha256("\n\x00\n".join(texts).encode()).hexdigest()[:12]


def git_commit() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                             timeout=10)
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def runs_dir() -> Path:
    d = data_dir() / "evals"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_run(kind: str, run: dict, at: str | None = None) -> Path:
    at = at or datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    path = runs_dir() / f"{kind}-{at}.json"
    path.write_text(json.dumps({**run, "kind": kind, "at": at}, indent=2))
    return path


def last_runs(kind: str, n: int = 2) -> list[dict]:
    files = sorted(runs_dir().glob(f"{kind}-*.json"), reverse=True)[:n]
    return [json.loads(f.read_text()) for f in files]


def _calibration_path() -> Path:
    return runs_dir() / "calibration.json"


def save_calibration(cal: dict) -> Path:
    path = _calibration_path()
    path.write_text(json.dumps(cal, indent=2))
    return path


def load_calibration() -> dict | None:
    path = _calibration_path()
    return json.loads(path.read_text()) if path.exists() else None


def cutoffs() -> tuple[int, int]:
    """(strong, maybe) from `python -m app.evals calibrate`, or the fit prompt's own 80 / 50."""
    from .metrics import PROMPT_CUTS
    cal = load_calibration()
    return (int(cal["strong"]), int(cal["maybe"])) if cal else PROMPT_CUTS


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:.3g}"
    return "-" if v is None else str(v)


def compare_text(kind: str) -> str:
    runs = last_runs(kind, 2)
    if not runs:
        return f"No {kind} runs yet."
    if len(runs) == 1:
        return f"Only one {kind} run so far ({runs[0]['at']}); run it again after a change to compare."
    new, old = runs
    lines = [f"{kind}: {old['at']} -> {new['at']}"]
    changed = [f"{k} {old.get(k)} -> {new.get(k)}" for k in ("model", "backend", "prompt", "commit", "cutoffs")
               if old.get(k) != new.get(k)]
    lines.append("Changed: " + (", ".join(changed) if changed else "nothing (same model, prompt and commit)"))
    for k, v in new.get("metrics", {}).items():
        if isinstance(v, dict):
            continue
        lines.append(f"  {k:<20} {_fmt(old.get('metrics', {}).get(k)):>8}  {_fmt(v):>8}")
    return "\n".join(lines)
