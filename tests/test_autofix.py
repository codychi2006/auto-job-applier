import json
import subprocess
from pathlib import Path

import pytest

from app import autofix, failures

PROFILE = {"first_name": "Jordan", "last_name": "Rivera", "email": "jordan.rivera@real.edu", "phone": "6315550199"}
CLEAN_DIFF = "--- a/app/filler.py\n+++ b/app/filler.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
LEAKY_DIFF = "--- a/tests/t.py\n+++ b/tests/t.py\n@@ -0,0 +1 @@\n+EMAIL = 'jordan.rivera@real.edu'\n"
VERDICT = {"kind": "code_bug", "summary": "The Apply button was read as Submit.", "cause": "weak sign",
           "commit_message": "Fix Apply read as Submit", "pr_title": "Fix: Apply read as Submit",
           "pr_body": "Root cause and fix."}


class FakeRun:
    """Stands in for git, gh, pytest and claude. Answers by the command's words."""

    def __init__(self, verdicts=None, diffs=None, names=None, pytest_rc=(0,), auth_rc=0, claude_out=None):
        self.calls, self.inputs = [], []
        self.verdicts = list(verdicts or [VERDICT])
        self.diffs = list(diffs or [CLEAN_DIFF])
        self.names = list(names or [["app/filler.py"]])
        self.pytest_rc = list(pytest_rc)
        self.auth_rc = auth_rc
        self.claude_out = claude_out

    def _pop(self, lst):
        return lst.pop(0) if len(lst) > 1 else lst[0]

    def __call__(self, args, *, cwd=None, timeout=None, input=None, env=None):
        args = [str(a) for a in args]
        self.calls.append(args)
        if input is not None:
            self.inputs.append(input)
        line = " ".join(args)
        out, rc = "", 0
        if "-p" in args and "--json-schema" in args:
            out = self.claude_out or json.dumps({"structured_output": self._pop(self.verdicts), "is_error": False})
        elif "worktree add" in line:
            Path(args[args.index("add") + 3]).mkdir(parents=True, exist_ok=True)
        elif "diff --cached --name-only" in line:
            out = "\n".join(self._pop(self.names))
        elif "diff --cached" in line:
            out = self._pop(self.diffs)
        elif "-m pytest" in line:
            rc = self._pop(self.pytest_rc)
            out = "1 failed" if rc else "10 passed"
        elif args[:3] == ["gh", "auth", "status"]:
            rc = self.auth_rc
        elif args[:3] == ["gh", "pr", "create"]:
            out = "https://github.com/codychi2006/auto-job-applier/pull/101\n"
        elif "remote get-url" in line:
            out = "https://github.com/codychi2006/auto-job-applier.git\n"
        return subprocess.CompletedProcess(args, rc, out, "")

    def ran(self, *words):
        return [c for c in self.calls if all(w in c for w in words)]


@pytest.fixture
def setup(tmp_db, monkeypatch):
    tmp_db.save_profile(PROFILE)
    monkeypatch.setattr(autofix.claude_code, "find_claude", lambda: "claude")
    monkeypatch.setattr(autofix.shutil, "which", lambda name: name)
    monkeypatch.setattr(failures, "ON_CAPTURE", [])
    fid = failures.capture(1, "Couldn't move to the next page: x", host="careers.oracle.com", fingerprint="fp",
                           html="<form><input value='jordan.rivera@real.edu'><textarea>my answer</textarea>"
                                "<script>var a=1</script><p>Apply now</p></form>", auto=True)
    return fid


def test_setup_problems_lists_missing_gh_login(setup):
    problems = autofix.setup_problems(run=FakeRun(auth_rc=1))
    assert any("gh auth login" in p for p in problems)
    assert autofix.setup_problems(run=FakeRun()) == []


def test_setup_problems_missing_claude(setup, monkeypatch):
    monkeypatch.setattr(autofix.claude_code, "find_claude", lambda: None)
    assert any("Claude Code" in p for p in autofix.setup_problems(run=FakeRun()))


def test_not_a_bug_stops_without_push(setup):
    run = FakeRun(verdicts=[{**VERDICT, "kind": "not_a_bug", "summary": "The site blocked the browser."}])
    assert autofix.diagnose(setup, run=run) == "not_a_bug"
    row = failures.get(setup)
    assert row["status"] == "not_a_bug" and "blocked" in row["summary"]
    assert not run.ran("push")


def test_code_bug_clean_opens_pr(setup):
    run = FakeRun()
    assert autofix.diagnose(setup, run=run) == "fix_ready"
    row = failures.get(setup)
    assert row["pr_url"].endswith("/pull/101") and row["branch"].startswith("autofix/")
    push = run.ran("push")
    assert len(push) == 1 and push[0][-1] == row["branch"] and "main" not in push[0][-1]
    pr = run.ran("gh", "pr", "create")[0]
    assert pr[pr.index("--base") + 1] == "main" and pr[pr.index("--head") + 1] == row["branch"]
    assert "careers.oracle.com" in pr[pr.index("--body") + 1]
    claude = run.ran("--json-schema")[0]
    assert claude[claude.index("--permission-mode") + 1] == "dontAsk"
    assert "Edit(./app/**)" in claude
    assert run.ran("worktree", "remove")


def test_evidence_redacted_before_claude(setup):
    autofix.diagnose(setup, run=FakeRun())
    page = (autofix.fix_dir(setup) / "evidence" / "page.html").read_text(encoding="utf-8")
    assert "jordan.rivera@real.edu" not in page and "my answer" not in page and "var a" not in page
    assert "Apply now" in page


def test_leak_blocks_push_after_retry(setup):
    run = FakeRun(diffs=[LEAKY_DIFF], names=[["tests/t.py"]])
    assert autofix.diagnose(setup, run=run) == "couldnt_fix"
    row = failures.get(setup)
    assert "your email" in row["summary"] and "jordan" not in row["summary"].lower()
    assert len(run.ran("--json-schema")) == 2 and not run.ran("push")
    assert not run.ran("worktree", "remove")  # kept for C to look at


def test_retry_fixes_leak_then_pushes(setup):
    run = FakeRun(diffs=[LEAKY_DIFF, CLEAN_DIFF], names=[["tests/t.py"], ["app/filler.py"]])
    assert autofix.diagnose(setup, run=run) == "fix_ready"
    assert len(run.ran("--json-schema")) == 2 and "your email" in run.inputs[1]
    assert len(run.ran("push")) == 1


def test_failing_tests_block_push(setup):
    run = FakeRun(pytest_rc=(1,))
    assert autofix.diagnose(setup, run=run) == "couldnt_fix"
    assert "tests" in failures.get(setup)["summary"].lower() and not run.ran("push")


def test_path_outside_allowed_blocked(setup):
    run = FakeRun(names=[["run.bat"]])
    assert autofix.diagnose(setup, run=run) == "couldnt_fix"
    assert "run.bat" in failures.get(setup)["summary"]


def test_no_change_is_couldnt_fix(setup):
    run = FakeRun(names=[[]])
    assert autofix.diagnose(setup, run=run) == "couldnt_fix"


def test_claude_usage_limit(setup):
    run = FakeRun(claude_out=json.dumps({"is_error": True, "result": "Claude usage limit reached"}))
    assert autofix.diagnose(setup, run=run) == "couldnt_fix"
    assert "usage limit" in failures.get(setup)["summary"]
    assert run.ran("worktree", "remove")


def test_redact_html_drops_values():
    html = "<input name=e value=\"me@real.com\"><textarea>secret words</textarea><style>.a{}</style><b>Hi</b>"
    out = autofix.redact_html(html, {"email": "me@real.com"})
    assert "me@real.com" not in out and "secret words" not in out and ".a{}" not in out and "Hi" in out


def test_pr_text_is_leak_checked(setup):
    run = FakeRun(verdicts=[{**VERDICT, "pr_body": "The form had jordan.rivera@real.edu in it."}])
    assert autofix.diagnose(setup, run=run) == "couldnt_fix"
    assert not run.ran("push") and "your email" in failures.get(setup)["summary"]


def test_claude_cannot_run_commands_or_edit_outside(setup):
    run = FakeRun()
    autofix.diagnose(setup, run=run)
    claude = run.ran("--json-schema")[0]
    allowed = claude[claude.index("--allowedTools") + 1:claude.index("--permission-mode")]
    assert not any(a.startswith("Bash") for a in allowed)
    assert "Bash" not in claude[claude.index("--tools") + 1]
    assert all(a.startswith(("Read", "Grep", "Glob")) or a in (
        "Edit(./app/**)", "Edit(./tests/**)", "Edit(./extension/**)", "Edit(./docs/**)",
        "Write(./app/**)", "Write(./tests/**)", "Write(./extension/**)", "Write(./docs/**)") for a in allowed)


class EnvRun(FakeRun):
    def __call__(self, args, *, cwd=None, timeout=None, input=None, env=None):
        if "-m" in [str(a) for a in args] and "pytest" in [str(a) for a in args]:
            self.test_env = env
        return super().__call__(args, cwd=cwd, timeout=timeout, input=input, env=env)


def test_app_test_run_has_no_github_credentials(setup, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "secret1")
    monkeypatch.setenv("GITHUB_TOKEN", "secret2")
    run = EnvRun()
    autofix.diagnose(setup, run=run)
    env = run.test_env
    assert env is not None and "GH_TOKEN" not in env and "GITHUB_TOKEN" not in env
    assert env.get("GIT_CONFIG_NOSYSTEM") == "1" and env.get("GH_CONFIG_DIR")
    assert env.get("HOME") != __import__("os").environ.get("HOME")


def test_risky_calls_in_change_are_refused(setup):
    risky = "--- a/tests/conftest.py\n+++ b/tests/conftest.py\n@@ -0,0 +1 @@\n+import subprocess; subprocess.run(['git','push'])\n"
    run = FakeRun(diffs=[risky], names=[["tests/conftest.py"]])
    assert autofix.diagnose(setup, run=run) == "couldnt_fix"
    assert not run.ran("-m", "pytest")  # never run
    assert "subprocess" in failures.get(setup)["summary"]


def test_start_resets_stuck_rows(setup):
    failures.set_status(setup, "diagnosing")
    autofix.reset_stuck()
    row = failures.get(setup)
    assert row["status"] == "couldnt_fix" and "restart" in row["summary"]


BIG_PAGE = ("<html><head><meta name=x>" + "<link rel=preload href=/a.css>" * 2000 + "</head><body>"
            + "<div class='hero'>" + "<svg><path d='M0 0 L10 10'/></svg>" * 6000
            + "<img src='data:image/png;base64," + "A" * 200_000 + "'>"
            + "<div style='" + "color:red;" * 20000 + "'>banner</div></div>"
            + "<div role='dialog' aria-modal='true'><h2>Sign in</h2><button>Sign in with Microsoft</button></div>"
            + "<iframe src='https://login.example.com/frame?token=abc'></iframe>"
            + "<form id=apply><label for=fn>First name</label><input id=fn name=firstName value='Jordan'>"
            + "<select name=country><option>US</option></select><button type=submit>Next</button></form>"
            + "</body></html>")


def test_big_page_keeps_the_form():
    out = autofix.redact_html(BIG_PAGE, PROFILE)
    assert len(out) <= autofix.PAGE_CAP
    assert 'name="firstName"' in out or "name=firstName" in out
    assert "Sign in with Microsoft" in out and "<svg" not in out and "base64" not in out


def test_page_outline_lists_controls_and_overlays():
    text = autofix.page_outline(BIG_PAGE, PROFILE)
    for want in ("First name", "firstName", "country", "Next", "Sign in with Microsoft", "dialog",
                 "login.example.com/frame"):
        assert want in text, want
    assert "token=abc" not in text and "Jordan" not in text


def test_outline_written_with_evidence(setup):
    autofix.diagnose(setup, run=FakeRun())
    assert (autofix.fix_dir(setup) / "evidence" / "page-outline.txt").exists()
