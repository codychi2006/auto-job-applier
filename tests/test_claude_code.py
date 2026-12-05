import json
import os
from types import SimpleNamespace

import pytest

from app import claude_code
from app.ai import AIError
from app.ai_models import FitScore


class Runner:
    def __init__(self, stdout=None, returncode=0, exc=None):
        self.calls, self.stdout, self.returncode, self.exc = [], stdout, returncode, exc

    def __call__(self, args, **kw):
        if self.exc:
            raise self.exc
        self.calls.append((args, kw))
        self.cwd_listing = os.listdir(kw["cwd"])
        self.sysprompt = open(args[args.index("--system-prompt-file") + 1], encoding="utf-8").read()
        return SimpleNamespace(stdout=self.stdout, stderr="", returncode=self.returncode)


def ok(payload):
    return json.dumps({"type": "result", "is_error": False, "result": "", "structured_output": payload})


def call(runner, user="hello", system=None):
    c = claude_code.ClaudeCodeClient(runner=runner, exe="claude")
    return c.beta.messages.parse(model="claude-sonnet-5-5", max_tokens=100, thinking={"type": "adaptive"},
                                 betas=["x"], fallbacks="default",
                                 system=system or [{"type": "text", "text": "Score jobs."}],
                                 messages=[{"role": "user", "content": user}], output_format=FitScore)


def test_builds_safe_command():
    r = Runner(ok({"score": 50, "reason": "r", "missing": []}))
    call(r)
    args, kw = r.calls[0]
    assert args[0] == "claude" and "-p" in args and "--bare" not in args
    assert args[args.index("--tools") + 1] == ""
    assert args[args.index("--setting-sources") + 1] == "project"
    assert args[args.index("--model") + 1] == "claude-sonnet-5-5"
    for flag in ("--disable-slash-commands", "--strict-mcp-config", "--no-session-persistence"):
        assert flag in args
    assert json.loads(args[args.index("--json-schema") + 1])["properties"]["score"]
    assert kw["input"] == "hello" and r.cwd_listing == []
    assert r.sysprompt.strip() == "Score jobs."


def test_parses_structured_output():
    out = call(Runner(ok({"score": 77, "reason": "good", "missing": ["Go"]})))
    assert out.stop_reason == "end_turn" and out.parsed_output.score == 77


def test_missing_structured_output_raises():
    r = Runner(json.dumps({"type": "result", "is_error": False, "result": "I can't help with that"}))
    with pytest.raises(AIError, match="can't help"):
        call(r)


def test_usage_limit_message():
    r = Runner(json.dumps({"type": "result", "is_error": True, "result": "Claude usage limit reached. Resets 5am"}),
               returncode=1)
    with pytest.raises(AIError, match="plan's usage limit"):
        call(r)


def test_not_logged_in_message():
    r = Runner(json.dumps({"type": "result", "is_error": True, "result": "Invalid API key · Please run /login"}),
               returncode=1)
    with pytest.raises(AIError, match="/login"):
        call(r)


def test_not_installed_message():
    with pytest.raises(AIError, match="isn't installed"):
        call(Runner(exc=FileNotFoundError()))


def test_non_json_output():
    with pytest.raises(AIError, match="Claude Code"):
        call(Runner("Error: unknown option '--foo'", returncode=1))


def test_quotes_and_spaces_in_prompt_survive():
    r = Runner(ok({"score": 1, "reason": "", "missing": []}))
    text = 'He said "hi" & left; C:\\Program Files\\x'
    call(r, user=text, system=[{"type": "text", "text": 'a "b"'}, {"type": "text", "text": "resume"}])
    assert r.calls[0][1]["input"] == text
    assert 'a "b"' in r.sysprompt and "resume" in r.sysprompt


def test_npm_cmd_shim_runs_node_directly(tmp_path, monkeypatch):
    shim = tmp_path / "claude.cmd"
    shim.write_text("@echo off")
    cli = tmp_path / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js"
    cli.parent.mkdir(parents=True)
    cli.write_text("")
    monkeypatch.setattr(claude_code.shutil, "which", lambda name: "/usr/bin/node" if name == "node" else None)
    assert claude_code.command_prefix(str(shim)) == ["/usr/bin/node", str(cli)]
    assert claude_code.command_prefix("C:/x/claude.exe") == ["C:/x/claude.exe"]


def test_npm_native_exe_runs_directly(tmp_path):
    shim = tmp_path / "claude.cmd"
    shim.write_text("@echo off")
    exe = tmp_path / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    assert claude_code.command_prefix(str(shim)) == [str(exe)]


def test_api_key_not_passed_to_claude_code(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "tok")
    r = Runner(stdout=ok({"score": 50, "summary": "x", "missing": []}))
    try:
        call(r)
    except Exception:
        pass
    env = r.calls[0][1]["env"]
    assert "ANTHROPIC_API_KEY" not in env and "ANTHROPIC_AUTH_TOKEN" not in env
    assert env.get("PATH") == os.environ.get("PATH")


@pytest.mark.parametrize("text", ["Claude usage limit reached", "Not logged in. Please run /login"])
def test_limit_and_signin_errors_stop_scoring(text):
    from app.ai import AIStop
    r = Runner(stdout=json.dumps({"type": "result", "is_error": True, "result": text}), returncode=1)
    with pytest.raises(AIStop):
        call(r)


def test_missing_claude_is_stop_error():
    from app.ai import AIStop
    with pytest.raises(AIStop):
        call(Runner(exc=FileNotFoundError()))
