"""Run Claude through the user's Claude Code sign-in (`claude -p`), billed to their Claude plan.

Exposes the same `beta.messages.parse(...)` surface that app/ai.py uses with the Anthropic SDK.
Claude Code runs from an empty temp folder with tools, plugins, MCP servers and user settings off,
so it can only answer the question.
"""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

TIMEOUT = 300


def find_claude() -> str | None:
    return shutil.which("claude")


def command_prefix(exe: str) -> list[str]:
    """npm installs a claude.cmd shim on Windows; batch files mangle JSON arguments, so run its node script directly."""
    if exe.lower().endswith((".cmd", ".bat")):
        pkg = Path(exe).parent / "node_modules" / "@anthropic-ai" / "claude-code"
        native = pkg / "bin" / "claude.exe"
        if native.exists():
            return [str(native)]
        cli = pkg / "cli.js"
        node = shutil.which("node")
        if cli.exists() and node:
            return [node, str(cli)]
    return [exe]


def _error(msg: str, stop: bool = False):
    from .ai import AIError, AIStop
    return (AIStop if stop else AIError)(msg)


NOT_INSTALLED = ("Claude Code isn't installed or isn't on PATH. Install it from claude.com/claude-code, "
                 "or switch the Claude connection to API key on the Profile page.")
_STOP_MARKERS = ("usage limit", "isn't signed in")


def _explain(text: str) -> str:
    t = (text or "").lower()
    if "usage limit" in t or "rate limit" in t or "limit reached" in t:
        return f"You've hit your Claude plan's usage limit. Try again later or lower the scoring cap. ({text.strip()[:200]})"
    if "/login" in t or "not logged in" in t or "invalid api key" in t or "authentication" in t:
        return "Claude Code isn't signed in. Open a terminal, run `claude`, then type /login."
    return f"Claude Code returned an error: {text.strip()[:300]}"


def _explained(text: str):
    msg = _explain(text)
    return _error(msg, stop=any(m in msg for m in _STOP_MARKERS))


def _child_env() -> dict:
    """Without ANTHROPIC_API_KEY, so Claude Code bills the user's plan rather than their API account."""
    return {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}


class _Messages:
    def __init__(self, owner):
        self._o = owner

    def parse(self, *, model, system, messages, output_format, **_ignored):
        return self._o._run(model, system, messages, output_format)


class ClaudeCodeClient:
    def __init__(self, runner=subprocess.run, exe: str | None = None):
        self._runner = runner
        self._exe = exe
        self.beta = SimpleNamespace(messages=_Messages(self))

    def _run(self, model, system, messages, output_format):
        exe = self._exe or find_claude()
        if not exe:
            raise _error(NOT_INSTALLED, stop=True)
        system_text = "\n\n".join(b["text"] for b in system) if isinstance(system, list) else str(system)
        user_text = messages[0]["content"]
        schema = json.dumps(output_format.model_json_schema())
        with tempfile.TemporaryDirectory(prefix="jobapp-") as tmp:
            work = Path(tmp) / "work"
            work.mkdir()
            sp = Path(tmp) / "system.txt"
            sp.write_text(system_text, encoding="utf-8")
            args = [*command_prefix(exe), "-p", "--output-format", "json", "--json-schema", schema, "--model", model,
                    "--system-prompt-file", str(sp), "--tools", "", "--disable-slash-commands",
                    "--strict-mcp-config", "--setting-sources", "project", "--no-session-persistence"]
            try:
                proc = self._runner(args, input=user_text, capture_output=True, text=True, encoding="utf-8",
                                    cwd=str(work), timeout=TIMEOUT, env=_child_env())
            except FileNotFoundError:
                raise _error(NOT_INSTALLED, stop=True)
            except subprocess.TimeoutExpired:
                raise _error("Claude Code took too long to answer. Try again.")
        try:
            data = json.loads(proc.stdout or "")
        except json.JSONDecodeError:
            raise _explained((proc.stdout or "") + " " + (getattr(proc, "stderr", "") or ""))
        if data.get("is_error") or proc.returncode != 0:
            raise _explained(str(data.get("result", "")))
        out = data.get("structured_output")
        if out is None:
            raise _error(f"Claude didn't return an answer in the expected format: {str(data.get('result', ''))[:300]}")
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        return SimpleNamespace(stop_reason="end_turn", parsed_output=output_format.model_validate(out),
                               stop_details=None, model=model, usage=SimpleNamespace(**usage),
                               cost_usd=data.get("total_cost_usd"), duration_ms=data.get("duration_ms"))
