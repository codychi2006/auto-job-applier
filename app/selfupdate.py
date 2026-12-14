"""Update app: pull merged fixes into this copy and restart; tell when a merged fix is live here.

run.bat / run.sh start the app again when it exits with RESTART_CODE.
"""
import json
import os
import re
import subprocess
import sys
import threading
import time

from . import failures
from .config import ROOT

RESTART_CODE = 3
REPO = "codychi2006/auto-job-applier"


def _run(args, *, cwd=None, timeout=120, input=None, env=None) -> subprocess.CompletedProcess:
    from .autofix import _run as run
    return run(args, cwd=cwd, timeout=timeout, input=input, env=env)


def status(run=_run) -> dict:
    """How many commits origin/main is ahead of this copy, and whether this copy has local edits."""
    run(["git", "-C", str(ROOT), "fetch", "-q", "origin", "main"], timeout=120)
    r = run(["git", "-C", str(ROOT), "rev-list", "--count", "HEAD..origin/main"])
    behind = int((r.stdout or "0").strip() or 0) if r.returncode == 0 and (r.stdout or "").strip().isdigit() else 0
    d = run(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"])
    return {"behind": behind, "dirty": bool((d.stdout or "").strip())}


def update(run=_run, busy: bool = False) -> str | None:
    """Pull origin/main into this copy (and install packages when requirements.txt changed). Returns why it didn't,
    or None when the app should restart."""
    if busy:
        return "Wait for the current run to finish (or stop it on Review), then press Update app."
    st = status(run)
    if st["dirty"]:
        return ("Your copy of the app has local changes, so Update app won't pull over them. "
                "Run `git status` in the app's folder to see them.")
    if not st["behind"]:
        return "The app is already up to date."
    req = ROOT / "requirements.txt"
    before = req.read_bytes() if req.exists() else b""
    r = run(["git", "-C", str(ROOT), "pull", "--ff-only", "origin", "main"], timeout=300)
    if r.returncode != 0:
        return "Couldn't pull the update: " + ((r.stderr or "") + (r.stdout or "")).strip()[-300:]
    after = req.read_bytes() if req.exists() else b""
    if after != before:
        p = run([sys.executable, "-m", "pip", "install", "-q", "-r", str(req)], timeout=900)
        if p.returncode != 0:
            return "Pulled the update but couldn't install its packages: " + (p.stderr or p.stdout or "")[-300:]
    return None


def restart_soon(exit=os._exit, delay: float = 1.0) -> threading.Thread:
    """Exit with RESTART_CODE after the page is sent; run.bat / run.sh start the app again."""
    def go():
        time.sleep(delay)
        exit(RESTART_CODE)
    t = threading.Thread(target=go, daemon=True)
    t.start()
    return t


def refresh_merged(run=_run) -> None:
    """fix_ready -> merged once its PR is merged on GitHub; merged -> live once that commit is in this copy."""
    for r in failures.list_all(500):
        try:
            if r["status"] == "fix_ready" and r["pr_url"]:
                m = re.search(r"/pull/(\d+)", r["pr_url"])
                if not m:
                    continue
                g = run(["gh", "api", f"repos/{REPO}/pulls/{m.group(1)}"], timeout=60)
                data = json.loads(g.stdout or "{}") if g.returncode == 0 else {}
                if data.get("merged") and data.get("merge_commit_sha"):
                    failures.set_status(r["id"], "merged", merge_sha=data["merge_commit_sha"])
                    r = {**r, "status": "merged", "merge_sha": data["merge_commit_sha"]}
            if r["status"] == "merged" and r["merge_sha"]:
                a = run(["git", "-C", str(ROOT), "merge-base", "--is-ancestor", r["merge_sha"], "HEAD"])
                if a.returncode == 0:
                    failures.set_status(r["id"], "live")
        except Exception:
            continue
