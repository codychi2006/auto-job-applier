"""Diagnose and fix: Claude Code looks into one failed run and, for a code bug, fixes it as a GitHub pull request.

The fix is made in a separate git worktree (data/fixes/<id>/repo) cut from origin/main, never in the running copy.
Claude Code gets the redacted evidence and may only read, edit and run the tests. The app then checks the change
itself (allowed folders, nothing personal, the whole test suite) before it commits, pushes a branch and opens a PR
with C's own git and gh sign-in. Only C merges.
"""
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from . import ai, claude_code, db, failures, leaks, privacy, trace
from .ai_models import FixVerdict
from .config import ROOT, data_dir

REPO = "codychi2006/auto-job-applier"
ALLOWED = ("app/", "tests/", "extension/", "docs/")
CLAUDE_TIMEOUT = 1800
TEST_TIMEOUT = 3600  # the whole suite, browser tests included, can take most of an hour
KEEP_FAILED_DAYS = 7
PROMPT = Path(__file__).parent / "autofix_prompt.md"
FOOTER = ("\n\n---\nMade by the app's **Diagnose and fix** from one failed run on `{host}`. The app ran the whole "
          "test suite and checked the change for personal details before pushing. Review it like any other PR: a "
          "fix built from one failure can be too narrow.")


class _Stop(Exception):
    """Diagnosis can't go on; the message is for C."""


_subprocess_run = subprocess.run  # tests swap this so no test runs real git, gh or claude


def _run(args, *, cwd=None, timeout=120, input=None, env=None) -> subprocess.CompletedProcess:
    try:
        return _subprocess_run([str(a) for a in args], cwd=cwd, timeout=timeout, input=input, env=env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
    except FileNotFoundError as e:
        return subprocess.CompletedProcess(args, 127, "", str(e))
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", f"took longer than {timeout // 60} minutes")


def fix_dir(fid: int) -> Path:
    return data_dir() / "fixes" / str(fid)


# ---- setup ----
def setup_problems(run=_run) -> list[str]:
    """What's missing before Diagnose and fix can work, one line each. Empty: ready."""
    out = []
    if not claude_code.find_claude():
        out.append("Claude Code isn't installed or isn't on PATH. Install it from claude.com/claude-code.")
    if not shutil.which("git"):
        out.append("Git isn't installed. Install it from git-scm.com.")
    if not shutil.which("gh"):
        out.append("GitHub's gh tool isn't installed. Install it from cli.github.com.")
    elif run(["gh", "auth", "status"], cwd=str(ROOT)).returncode != 0:
        out.append("gh isn't signed in to GitHub. Run `gh auth login` in a terminal.")
    if shutil.which("git"):
        r = run(["git", "-C", str(ROOT), "remote", "get-url", "origin"])
        if r.returncode != 0 or REPO not in (r.stdout or ""):
            out.append(f"The app's folder isn't a git clone of github.com/{REPO}.")
    return out


_SETUP_CACHE = {"at": 0.0, "problems": None}


def setup_problems_cached(run=_run) -> list[str]:
    """setup_problems, remembered for 10 minutes so a failing run never waits on gh."""
    if _SETUP_CACHE["problems"] is None or time.time() - _SETUP_CACHE["at"] > 600:
        _SETUP_CACHE.update(at=time.time(), problems=setup_problems(run))
    return _SETUP_CACHE["problems"]


# ---- evidence ----
PAGE_CAP = 300_000
_DROP_TAGS = ("script", "style", "noscript", "svg", "template", "link", "meta", "picture", "video", "audio", "canvas")
_DROP_ATTRS = ("style", "srcset", "nonce", "integrity")


def _soup(html: str):
    from bs4 import BeautifulSoup, Comment
    soup = BeautifulSoup(html or "", "html.parser")
    for t in soup.find_all(_DROP_TAGS):
        t.decompose()
    for c in soup.find_all(string=lambda x: isinstance(x, Comment)):
        c.extract()
    return soup


def _clean_url(v: str) -> str:
    return "" if str(v).startswith("data:") else trace.clean_url(v) if "://" in str(v) else str(v).split("?")[0]


def redact_html(html: str, profile: dict) -> str:
    """The page as Claude reads it: no scripts, styles, icons, images' data or typed values, links without their
    query strings, C's details replaced. Bulk goes first so the form fits under PAGE_CAP; a page still too long keeps
    its body's end (where apply forms and sign-in boxes usually are) as well as its start."""
    soup = _soup(html)
    for t in soup.find_all(True):
        for a in list(t.attrs):
            v = t.attrs[a]
            if a in _DROP_ATTRS or (a == "value" and t.name in ("input", "option") and
                                    t.get("type", "").lower() not in ("submit", "button")) or \
                    (isinstance(v, str) and v.startswith("data:")):
                del t.attrs[a]
            elif a in ("href", "src", "action") and isinstance(v, str):
                t.attrs[a] = _clean_url(v)
        if t.name == "textarea":
            t.clear()
    body = soup.body or soup
    out = privacy.redact(str(body), profile)
    if len(out) > PAGE_CAP:
        cut = len(out) - PAGE_CAP + 200
        half = PAGE_CAP // 3
        out = out[:half] + f"\n<!-- [{cut} characters of the page cut here] -->\n" + out[-(PAGE_CAP - half - 200):]
    return out


def page_outline(html: str, profile: dict) -> str:
    """A short list of what's on the page that matters for applying: headings, dialogs, frames, forms and their
    boxes and buttons, links that look like actions. Never cut, so Claude sees the form even on a huge page."""
    soup = _soup(html)
    lines = []

    def label_for(t):
        if t.get("id"):
            lab = soup.find("label", attrs={"for": t["id"]})
            if lab:
                return " ".join(lab.get_text(" ").split())
        return t.get("aria-label") or t.get("placeholder") or ""

    for t in soup.find_all(True):
        n = t.name
        text = " ".join(t.get_text(" ").split())[:120]
        if n in ("h1", "h2", "h3"):
            lines.append(f"{n}: {text}")
        elif t.get("role") in ("dialog", "alertdialog") or n == "dialog" or t.get("aria-modal") == "true":
            lines.append(f"dialog (overlay): {text}")
        elif n == "iframe":
            lines.append(f"iframe: {_clean_url(t.get('src', ''))} title={t.get('title', '')!r}")
        elif n == "form":
            lines.append(f"form id={t.get('id', '')!r} action={_clean_url(t.get('action', ''))!r}")
        elif n in ("input", "select", "textarea"):
            kind = t.get("type", n) if n == "input" else n
            if kind == "hidden":
                continue
            req = " required" if t.has_attr("required") or t.get("aria-required") == "true" else ""
            lines.append(f"  {kind} name={t.get('name', '')!r} id={t.get('id', '')!r} label={label_for(t)!r}{req}")
        elif n == "button" or (n == "a" and t.get("role") == "button") or (n == "input" and t.get("type") == "submit"):
            lines.append(f"  button: {text}")
        elif n == "a" and re.search(r"apply|sign|log ?in|continue|next|start", text, re.I):
            lines.append(f"  link: {text} -> {_clean_url(t.get('href', ''))}")
    return privacy.redact("\n".join(lines), profile)


def _write_evidence(fid: int, dest: Path, profile: dict) -> None:
    src = failures.evidence_dir(fid)
    dest.mkdir(parents=True, exist_ok=True)
    t = src / "trace.jsonl"
    lines = t.read_text(encoding="utf-8").splitlines() if t.exists() else []
    (dest / "trace.jsonl").write_text("\n".join(privacy.redact(l, profile) for l in lines) + "\n", encoding="utf-8")
    p = src / "page.html"
    if p.exists():
        raw = p.read_text(encoding="utf-8")
        (dest / "page.html").write_text(redact_html(raw, profile), encoding="utf-8")
        (dest / "page-outline.txt").write_text(page_outline(raw, profile), encoding="utf-8")
    f = src / "failure.json"
    info = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    info = {k: privacy.redact(v, profile) if isinstance(v, str) else v for k, v in info.items()}
    (dest / "failure.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")


def _page_text(fid: int) -> str:
    p = failures.evidence_dir(fid) / "page.html"
    if not p.exists():
        return ""
    try:
        from bs4 import BeautifulSoup
        return BeautifulSoup(p.read_text(encoding="utf-8"), "html.parser").get_text(" ")
    except Exception:
        return ""


# ---- git / claude ----
def _git(run, *args, cwd=None) -> str:
    r = run(["git", *args], cwd=cwd or str(ROOT), timeout=300)
    if r.returncode != 0:
        raise _Stop(f"git {args[0]} failed: {((r.stderr or '') + (r.stdout or '')).strip()[-300:]}")
    return r.stdout or ""


def _python(wt: Path, base: Path, run) -> str:
    """The app's own Python, or a venv of the fix's own when origin/main needs other packages."""
    mine, theirs = ROOT / "requirements.txt", wt / "requirements.txt"
    if not theirs.exists() or not mine.exists() or theirs.read_bytes() == mine.read_bytes():
        return sys.executable
    venv = base / "venv"
    if run([sys.executable, "-m", "venv", str(venv)], timeout=300).returncode != 0:
        raise _Stop("Couldn't make a Python environment for the fix.")
    py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if run([str(py), "-m", "pip", "install", "-q", "-r", str(theirs)], timeout=900).returncode != 0:
        raise _Stop("Couldn't install the packages the latest code needs.")
    return str(py)


def _claude_env(py: str) -> dict:
    """Claude Code's environment: no API key (it bills C's plan)."""
    return claude_code._child_env()


_SECRET_ENV = re.compile(r"^(GH_|GITHUB_|GIT_ASKPASS|SSH_AUTH_SOCK|SSH_ASKPASS|ANTHROPIC_|AWS_|AZURE_)", re.I)


def _test_env(base: Path) -> dict:
    """The app's own test run executes code Claude wrote, so it runs without GitHub or git sign-ins: no tokens,
    an empty home folder, and no system or global git config (where credential helpers live)."""
    home = base / "home"
    (home / "gh").mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not _SECRET_ENV.match(k)}
    env.update(HOME=str(home), USERPROFILE=str(home), GH_CONFIG_DIR=str(home / "gh"), GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    return env


# Code a fix may not add: it would run on this computer during the test run, before C has seen it.
RISKY = re.compile(r"\b(subprocess|os\.system|os\.popen|os\.exec\w*|os\.spawn\w*|socket|urllib|requests|httpx|"
                   r"ctypes|shutil\.rmtree|eval|exec|__import__|importlib|pty|webbrowser)\b")


def _risky(added: str) -> list[str]:
    hits = sorted({m.group(1) for m in RISKY.finditer(added)})
    return [f"It adds code that runs programs, reaches the network or deletes files ({', '.join(hits)}), so the app "
            "won't run it before you've seen it. Fix this one by hand."] if hits else []


def _ask(exe: str, wt: Path, ev: Path, py: str, task: str, run) -> FixVerdict:
    schema = json.dumps(FixVerdict.model_json_schema())
    args = [*claude_code.command_prefix(exe), "-p", "--output-format", "json", "--json-schema", schema,
            "--model", ai.writing_model(), "--append-system-prompt-file", str(PROMPT), "--add-dir", str(ev),
            "--tools", "Read,Edit,Write,Grep,Glob",
            "--allowedTools", "Read", "Grep", "Glob", *(f"{t}(./{d}**)" for t in ("Edit", "Write") for d in ALLOWED),
            "--permission-mode", "dontAsk", "--strict-mcp-config", "--setting-sources", "project",
            "--no-session-persistence"]
    r = run(args, cwd=str(wt), timeout=CLAUDE_TIMEOUT, input=task, env=_claude_env(py))
    try:
        data = json.loads(r.stdout or "")
    except json.JSONDecodeError:
        raise _Stop(claude_code._explain((r.stdout or "") + " " + (r.stderr or "")))
    if data.get("is_error") or r.returncode != 0:
        raise _Stop(claude_code._explain(str(data.get("result", ""))))
    out = data.get("structured_output")
    if out is None:
        raise _Stop("Claude Code didn't give a verdict.")
    return FixVerdict.model_validate(out)


def _task(f: dict, ev: Path) -> str:
    return (f"The evidence is in {ev}. The run failed on {f['host'] or 'an unknown site'} with this message:\n"
            f"{f['message']}\n" + (f"The person's note: {f['note']}\n" if f.get("note") else "") +
            "Run the tests with: python -m pytest -q -p no:cacheprovider")


def _private(fid: int) -> list:
    return leaks.private_texts() + [("the failed page", _page_text(fid))]


def _check(wt: Path, py: str, fid: int, profile: dict, run) -> list[str]:
    """The app's own checks of the change. Empty: it can be pushed."""
    _git(run, "-C", str(wt), "add", "-A")
    names = [n for n in _git(run, "-C", str(wt), "diff", "--cached", "--name-only").splitlines() if n.strip()]
    if not names:
        return ["Claude said it fixed the bug but changed no files."]
    problems = []
    outside = [n for n in names if not n.startswith(ALLOWED)]
    if outside:
        problems.append(f"It changes files outside app/, tests/, extension/ and docs/: {', '.join(outside[:5])}.")
    diff = _git(run, "-C", str(wt), "diff", "--cached")
    added = leaks.added_lines(diff)
    problems += leaks.find(added, profile, _private(fid))
    risky = _risky(added)
    if risky:
        return problems + risky
    r = run([py, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=str(wt), timeout=TEST_TIMEOUT,
            env=_test_env(wt.parent))
    if r.returncode != 0:
        tail = "\n".join(((r.stdout or "") + (r.stderr or "")).strip().splitlines()[-60:])
        problems.append("The app's own run of the tests failed:\n" + tail)
    return problems


def _remove_worktree(wt: Path, branch: str, run, drop_branch: bool) -> None:
    run(["git", "-C", str(ROOT), "worktree", "remove", "--force", str(wt)], timeout=120)
    if drop_branch:
        run(["git", "-C", str(ROOT), "branch", "-D", branch], timeout=60)


def _slug(host: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (host or "site").lower()).strip("-")[:30] or "site"


def diagnose(fid: int, run=_run) -> str:
    """Look into one failure and, for a code bug that passes the app's checks, open a PR. Returns the final status."""
    f = failures.get(fid)
    if f is None:
        return "couldnt_fix"
    profile = db.get_profile()
    base = fix_dir(fid)
    wt, ev = base / "repo", base / "evidence"
    branch = f"autofix/{datetime.now():%Y%m%d}-{_slug(f['host'])}-{fid}"
    failures.set_status(fid, "diagnosing", branch=None, pr_url=None, summary=None)
    trace.log("autofix.start", job=f["job_id"], failure=fid)
    made = False
    try:
        exe = claude_code.find_claude()
        if not exe:
            raise _Stop(claude_code.NOT_INSTALLED)
        if wt.exists():  # an earlier attempt's copy
            _remove_worktree(wt, branch, run, drop_branch=True)
        base.mkdir(parents=True, exist_ok=True)
        _git(run, "-C", str(ROOT), "fetch", "origin", "main")
        _git(run, "-C", str(ROOT), "worktree", "add", "-B", branch, str(wt), "origin/main")
        made = True
        _write_evidence(fid, ev, profile)
        py = _python(wt, base, run)
        task = _task(f, ev)
        verdict = _ask(exe, wt, ev, py, task, run)
        if verdict.kind != "code_bug":
            status = "not_a_bug" if verdict.kind == "not_a_bug" else "unsure"
            failures.set_status(fid, status, summary=verdict.summary)
            _remove_worktree(wt, branch, run, drop_branch=True)
            return status
        problems = _check(wt, py, fid, profile, run)
        if problems:
            verdict = _ask(exe, wt, ev, py, task + "\n\nYour change was checked and can't be pushed yet. Fix these, "
                           "keeping the fix, then answer again:\n- " + "\n- ".join(problems), run)
            problems = _check(wt, py, fid, profile, run) if verdict.kind == "code_bug" else \
                ["On a second look Claude wasn't sure it is a code bug: " + verdict.summary]
        message = (verdict.commit_message or verdict.pr_title or "Fix a failed run").strip()
        title = (verdict.pr_title or message.splitlines()[0])[:120]
        body = (verdict.pr_body or verdict.cause or verdict.summary) + FOOTER.format(host=f["host"] or "a site")
        if not problems:  # the PR's words go public too
            problems = [p.replace("It ", "The pull request text ", 1)
                        for p in leaks.find("\n".join((message, title, body)), profile, _private(fid))]
        if problems:
            failures.set_status(fid, "couldnt_fix", summary="Nothing was pushed. " + " ".join(problems)[:2000])
            return "couldnt_fix"  # the copy stays for KEEP_FAILED_DAYS so C can look at it
        _git(run, "-C", str(wt), "commit", "-q", "-m",
             message + f"\n\nMade by Diagnose and fix from one failed run on {f['host'] or 'a site'}.")
        _git(run, "-C", str(wt), "push", "-u", "origin", branch)
        r = run(["gh", "pr", "create", "--repo", REPO, "--base", "main", "--head", branch,
                 "--title", title, "--body", body,
                 "--assignee", "@me"], cwd=str(wt), timeout=120)
        if r.returncode != 0:
            raise _Stop(f"The branch {branch} was pushed but the PR couldn't be opened: "
                        f"{(r.stderr or r.stdout or '').strip()[-300:]}")
        url = (r.stdout or "").strip().splitlines()[-1] if (r.stdout or "").strip() else ""
        failures.set_status(fid, "fix_ready", summary=verdict.summary, branch=branch, pr_url=url)
        _remove_worktree(wt, branch, run, drop_branch=False)
        trace.log("autofix.pr", job=f["job_id"], failure=fid)
        return "fix_ready"
    except _Stop as e:
        failures.set_status(fid, "couldnt_fix", summary=str(e))
        if made:
            _remove_worktree(wt, branch, run, drop_branch=True)
        return "couldnt_fix"
    except Exception as e:  # never leave a row stuck in "diagnosing"
        failures.set_status(fid, "couldnt_fix", summary=f"Diagnose and fix stopped: {type(e).__name__}: {e}")
        if made:
            _remove_worktree(wt, branch, run, drop_branch=True)
        return "couldnt_fix"


def cleanup_old(run=_run, now: float | None = None) -> None:
    """Drop the kept copies of rejected fixes after KEEP_FAILED_DAYS, and evidence after 30 days."""
    root = data_dir() / "fixes"
    cutoff = (now or time.time()) - KEEP_FAILED_DAYS * 86400
    if root.exists():
        for d in root.iterdir():
            try:
                if d.is_dir() and d.stat().st_mtime < cutoff:
                    if (d / "repo").exists():
                        run(["git", "-C", str(ROOT), "worktree", "remove", "--force", str(d / "repo")], timeout=120)
                    shutil.rmtree(d, ignore_errors=True)
            except OSError:
                pass
    failures.prune_evidence(30, now)


# ---- one diagnosis at a time; automatic mode ----
_LOCK = threading.Lock()
_QUEUE: "queue.Queue[int]" = queue.Queue()
_WORKER: dict = {"thread": None}
DEFAULT_CAP = 3


def auto_on() -> bool:
    return db.get_setting("autofix_auto", "1") != "0"


def daily_cap() -> int:
    v = db.get_setting("autofix_cap", str(DEFAULT_CAP))
    return int(v) if str(v).isdigit() else DEFAULT_CAP


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _auto_count_today() -> int:
    day, _, n = db.get_setting("autofix_auto_count", "").partition(":")
    return int(n) if day == _today() and n.isdigit() else 0


def paused_today() -> bool:
    """A usage limit stopped automatic mode for the rest of today."""
    return db.get_setting("autofix_paused_on", "") == _today()


def request(fid: int, auto: bool = False) -> str | None:
    """Queue a diagnosis. Returns why it wasn't queued, or None. auto: started by automatic mode (capped, once per
    signature, not for stops the runner already explains); C's own presses skip those limits."""
    problems = setup_problems_cached()
    if problems:
        return " ".join(problems)
    with _LOCK:
        f = failures.get(fid)
        if f is None:
            return "That failure is gone."
        if f["status"] in ("waiting", "diagnosing"):
            return "That failure is already being looked into."
        if auto:
            if not auto_on():
                return "Automatic diagnosis is off."
            if paused_today():
                return "Automatic diagnosis is paused until tomorrow (Claude usage limit)."
            if failures.not_a_bug_message(f["message"]):
                return "The app already explains this stop."
            if failures.diagnosed(f["signature"]):
                return "The same failure was already looked into."
            n = _auto_count_today()
            if n >= daily_cap():
                return "Today's automatic diagnoses are used up."
            db.set_setting("autofix_auto_count", f"{_today()}:{n + 1}")
        failures.set_status(fid, "waiting")
    _QUEUE.put(fid)
    _ensure_worker()
    return None


def on_capture(fid: int) -> None:
    """From the runner's thread: decide on a thread of its own, so a failing run never waits on the setup check."""
    threading.Thread(target=request, args=(fid, True), name="autofix-request", daemon=True).start()


def busy() -> bool:
    """A diagnosis is queued or running (Update app waits for it)."""
    with db.db() as c:
        return c.execute("SELECT 1 FROM failures WHERE status IN ('waiting','diagnosing') LIMIT 1").fetchone() \
            is not None


def reset_stuck() -> None:
    """Diagnoses cut off by a restart or a crash are never picked up again: say so, so they can be started again."""
    with db.db() as c:
        ids = [r[0] for r in c.execute("SELECT id FROM failures WHERE status IN ('waiting','diagnosing')")]
    for fid in ids:
        failures.set_status(fid, "couldnt_fix", summary="Stopped when the app restarted. Press Try once more.")


def _ensure_worker() -> None:
    with _LOCK:
        t = _WORKER["thread"]
        if t is None or not t.is_alive():
            t = threading.Thread(target=_work, name="autofix", daemon=True)
            _WORKER["thread"] = t
            t.start()


def _work() -> None:
    while True:
        try:
            fid = _QUEUE.get(timeout=5)
        except queue.Empty:
            return
        try:
            diagnose(fid)
            f = failures.get(fid) or {}
            if f.get("status") == "couldnt_fix" and "usage limit" in (f.get("summary") or "").lower():
                db.set_setting("autofix_paused_on", _today())
        except Exception:
            pass
        finally:
            _QUEUE.task_done()


def fixes_waiting() -> int:
    """Fixes C hasn't merged yet (the nav's count)."""
    with db.db() as c:
        return c.execute("SELECT COUNT(*) FROM failures WHERE status='fix_ready'").fetchone()[0]


def start() -> None:
    """At app start: automatic mode listens for failures, the setup check is warmed, old copies are cleaned up.
    (Not on import, so tests never start a real diagnosis.)"""
    reset_stuck()
    if on_capture not in failures.ON_CAPTURE:
        failures.ON_CAPTURE.append(on_capture)
    threading.Thread(target=lambda: (setup_problems_cached(), cleanup_old()), daemon=True).start()
