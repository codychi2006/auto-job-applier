import subprocess

import pytest
from fastapi.testclient import TestClient

from app import failures, selfupdate
from tests.conftest import make_job


class Git:
    def __init__(self, behind=2, dirty="", pull_rc=0, on_pull=None, merged=None, ancestor=0):
        self.calls, self.behind, self.dirty, self.pull_rc = [], behind, dirty, pull_rc
        self.on_pull, self.merged, self.ancestor = on_pull, merged, ancestor

    def __call__(self, args, *, cwd=None, timeout=None, input=None, env=None):
        args = [str(a) for a in args]
        self.calls.append(args)
        out, rc = "", 0
        if "rev-list" in args:
            out = f"{self.behind}\n"
        elif "status" in args and "--porcelain" in args:
            out = self.dirty
        elif "pull" in args:
            rc = self.pull_rc
            if self.on_pull:
                self.on_pull()
        elif args[:2] == ["gh", "api"]:
            out = json_pr(self.merged)
        elif "merge-base" in args:
            rc = self.ancestor
        return subprocess.CompletedProcess(args, rc, out, "")

    def ran(self, word):
        return [c for c in self.calls if word in c]


def json_pr(sha):
    import json
    return json.dumps({"merged": bool(sha), "merge_commit_sha": sha})


def test_status_reports_behind_and_dirty():
    assert selfupdate.status(run=Git(behind=3, dirty=" M app/x.py\n")) == {"behind": 3, "dirty": True}


def test_update_refuses_when_busy():
    git = Git()
    assert "current run" in selfupdate.update(run=git, busy=True)
    assert not git.ran("pull")


def test_update_refuses_dirty():
    git = Git(dirty=" M app/main.py\n")
    assert "local changes" in selfupdate.update(run=git, busy=False)
    assert not git.ran("pull")


def test_update_refuses_when_nothing_new():
    assert "up to date" in selfupdate.update(run=Git(behind=0), busy=False)


def test_update_pulls_and_installs_when_requirements_change(tmp_path, monkeypatch):
    req = tmp_path / "requirements.txt"
    req.write_text("a\n")
    monkeypatch.setattr(selfupdate, "ROOT", tmp_path)
    git = Git(on_pull=lambda: req.write_text("a\nb\n"))
    assert selfupdate.update(run=git, busy=False) is None
    assert git.ran("pull") and git.ran("pip")
    git2 = Git()
    assert selfupdate.update(run=git2, busy=False) is None and not git2.ran("pip")


def test_update_reports_failed_pull():
    assert "couldn't" in selfupdate.update(run=Git(pull_rc=1), busy=False).lower()


def test_restart_soon_exits_with_3():
    codes = []
    t = selfupdate.restart_soon(exit=codes.append, delay=0)
    t.join(2)
    assert codes == [3]


def test_refresh_marks_merged_then_live(tmp_db):
    fid = failures.capture(1, "x", host="a.com")
    failures.set_status(fid, "fix_ready", pr_url="https://github.com/codychi2006/auto-job-applier/pull/101")
    selfupdate.refresh_merged(run=Git(merged=None))
    assert failures.get(fid)["status"] == "fix_ready"
    selfupdate.refresh_merged(run=Git(merged="abc123", ancestor=1))
    row = failures.get(fid)
    assert row["status"] == "merged" and row["merge_sha"] == "abc123"
    selfupdate.refresh_merged(run=Git(merged="abc123", ancestor=0))
    assert failures.get(fid)["status"] == "live"


def test_live_fix_offers_try_again_for_same_signature(tmp_db, monkeypatch):
    from app import autofix
    from app.main import app
    monkeypatch.setattr(autofix, "setup_problems_cached", lambda run=None: [])
    monkeypatch.setattr(selfupdate, "refresh_merged", lambda run=None: None)
    monkeypatch.setattr(selfupdate, "status", lambda run=None: {"behind": 0, "dirty": False})
    monkeypatch.setattr(failures, "ON_CAPTURE", [])
    for i in range(3):
        tmp_db.upsert_job(make_job(external_id=str(i), title=f"Job {i}"))
    ids = [j["id"] for j in tmp_db.list_jobs()]
    fixed = failures.capture(ids[0], "Couldn't read the page: 1", host="a.com", fingerprint="fp")
    same = failures.capture(ids[1], "Couldn't read the page: 2", host="a.com", fingerprint="fp")
    failures.capture(ids[2], "Couldn't read the page: 3", host="b.com", fingerprint="fp")
    failures.set_status(fixed, "live", pr_url="https://github.com/x/y/pull/1")
    text = TestClient(app).get("/fixes").text
    assert text.count("Try again</button>") == 2  # the job the fix came from and the one that failed the same way
    assert f'value="{ids[0]}"' in text and f'value="{ids[1]}"' in text and f'value="{ids[2]}"' not in text
