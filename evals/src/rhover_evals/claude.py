"""Drive Claude Code headless (``claude -p``) for evaluation runs.

Claude Code is not an Agent Plugins client: it reads its own plugin manifest
rather than the portable ``plugin.json`` and ``mcp.json``. The repository
therefore ships a Claude Code marketplace entry
(``.claude-plugin/marketplace.json``) that points at the portable package.
For a run, this module builds a throwaway Claude Code plugin from that entry
(the same skills and MCP server definition, with the server URL pointed at
the loopback simulator) and loads it with ``--plugin-dir``. The entry names
Claude's sign-in-first address; the simulator answers before sign-in, like the
public route, because a headless session cannot sign in. Validation keeps
the marketplace entry and the portable package in agreement.

Every session is isolated from the operator's own setup: no user, project or
local settings (so no installed plugins), no claude.ai connectors, only the
Skill and ToolSearch built-in tools, permission only for the Rhover server's
tools, and a scratch working directory. API-key variables are removed from
the environment so runs use the signed-in Claude subscription only.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import REPO_ROOT

PLUGIN_NAME = "rhover"
SERVER_NAME = "rhover"
TOOL_PREFIX = f"mcp__plugin_{PLUGIN_NAME}_{SERVER_NAME}__"
SKILL_PREFIX = f"{PLUGIN_NAME}:"
BUILTIN_TOOLS = "Skill,ToolSearch"
STRIPPED_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX")


class ClaudeUnavailable(RuntimeError):
    """Claude Code is missing or not signed in with a Claude subscription."""


def marketplace_entry(repo: Path = REPO_ROOT) -> dict:
    data = json.loads((repo / ".claude-plugin" / "marketplace.json").read_text())
    for entry in data["plugins"]:
        if entry["name"] == PLUGIN_NAME:
            return entry
    raise KeyError(f"no {PLUGIN_NAME!r} entry in .claude-plugin/marketplace.json")


def build_plugin(dest: Path, server_url: str, with_skills: bool, repo: Path = REPO_ROOT) -> Path:
    """Write a Claude Code plugin equivalent to the marketplace entry.

    ``with_skills=False`` builds the no-skill baseline: the same MCP server and
    server instructions, without the plugin's skills.
    """
    entry = marketplace_entry(repo)
    source = (repo / entry["source"]).resolve()
    if dest.exists():
        shutil.rmtree(dest)
    (dest / ".claude-plugin").mkdir(parents=True)
    servers = json.loads(json.dumps(entry["mcpServers"]))
    servers[SERVER_NAME]["url"] = server_url
    manifest = {
        "name": entry["name"],
        "version": entry["version"],
        "description": entry["description"],
        "mcpServers": servers,
    }
    if with_skills:
        for skill in entry["skills"]:
            shutil.copytree(source / skill, dest / "skills" / Path(skill).name)
    (dest / ".claude-plugin" / "plugin.json").write_text(json.dumps(manifest, indent=2))
    return dest


def preflight(claude: str = "claude") -> dict:
    """Require Claude Code signed in with a claude.ai subscription (no API billing)."""
    if shutil.which(claude) is None:
        raise ClaudeUnavailable(f"{claude!r} is not on PATH; install Claude Code")
    out = subprocess.run([claude, "auth", "status"], capture_output=True, text=True, env=_env(), timeout=60)
    try:
        status = json.loads(out.stdout)
    except json.JSONDecodeError as exc:
        raise ClaudeUnavailable(f"could not read `claude auth status`: {out.stdout or out.stderr}") from exc
    if not status.get("loggedIn") or status.get("authMethod") != "claude.ai":
        raise ClaudeUnavailable(
            "Claude Code must be signed in with a Claude subscription (`claude auth login`); "
            f"got loggedIn={status.get('loggedIn')} authMethod={status.get('authMethod')}"
        )
    version = subprocess.run([claude, "--version"], capture_output=True, text=True, timeout=60).stdout.strip()
    return {"claudeVersion": version, "subscriptionType": status.get("subscriptionType")}


def _env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in STRIPPED_ENV}
    env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"
    return env


@dataclass
class Turn:
    """What one ``claude -p`` invocation did."""

    user: str
    texts: list[str] = field(default_factory=list)
    tool_uses: list[dict] = field(default_factory=list)
    result: str = ""
    subtype: str = ""
    is_error: bool = False
    num_turns: int = 0
    list_cost_usd: float = 0.0
    duration_ms: int = 0
    stderr: str = ""

    @property
    def visible_text(self) -> str:
        """What the person sees: the assistant's text for this turn."""
        return "\n\n".join(t for t in self.texts if t.strip()) or self.result

    def to_dict(self) -> dict:
        return {
            "user": self.user,
            "texts": self.texts,
            "toolUses": self.tool_uses,
            "result": self.result,
            "subtype": self.subtype,
            "isError": self.is_error,
            "numTurns": self.num_turns,
            "listCostUsd": self.list_cost_usd,
            "durationMs": self.duration_ms,
        }


def parse_stream(lines: list[str], user: str) -> Turn:
    turn = Turn(user=user)
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = event.get("type")
        if kind == "assistant":
            for block in event.get("message", {}).get("content", []):
                if block.get("type") == "text":
                    turn.texts.append(block.get("text", ""))
                elif block.get("type") == "tool_use":
                    turn.tool_uses.append({"name": block.get("name"), "input": block.get("input", {})})
        elif kind == "result":
            turn.result = event.get("result") or ""
            turn.subtype = event.get("subtype", "")
            turn.is_error = bool(event.get("is_error"))
            turn.num_turns = event.get("num_turns", 0)
            turn.list_cost_usd = float(event.get("total_cost_usd") or 0.0)
            turn.duration_ms = event.get("duration_ms", 0)
    return turn


@dataclass
class Session:
    """One isolated Claude Code conversation with the plugin loaded."""

    plugin_dir: Path
    workdir: Path
    model: str
    max_agent_turns: int = 12
    timeout: int = 420
    claude: str = "claude"
    session_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    started: bool = False

    def send(self, message: str) -> Turn:
        cmd = [
            self.claude,
            "-p",
            message,
            "--plugin-dir",
            str(self.plugin_dir),
            "--model",
            self.model,
            "--setting-sources",
            "",
            "--tools",
            BUILTIN_TOOLS,
            "--allowedTools",
            TOOL_PREFIX.rstrip("_"),
            "--output-format",
            "stream-json",
            "--verbose",
            "--max-turns",
            str(self.max_agent_turns),
        ]
        cmd += ["--resume", self.session_id] if self.started else ["--session-id", self.session_id]
        self.workdir.mkdir(parents=True, exist_ok=True)
        try:
            proc = subprocess.run(
                cmd,
                cwd=self.workdir,
                env=_env(),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=self.timeout,
            )
            stdout, stderr = proc.stdout, proc.stderr
        except subprocess.TimeoutExpired as exc:
            stdout = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            stderr = f"timed out after {self.timeout}s"
        self.started = True
        turn = parse_stream(stdout.splitlines(), message)
        turn.stderr = stderr[-2000:]
        if not turn.subtype:
            turn.is_error = True
            turn.subtype = "no_result"
        return turn


def interactive(plugin_dir: Path, workdir: Path, model: str | None, claude: str = "claude") -> int:
    """Start an interactive Claude Code session with the same isolation as eval runs."""
    cmd = [
        claude,
        "--plugin-dir",
        str(plugin_dir),
        "--setting-sources",
        "",
        "--tools",
        BUILTIN_TOOLS,
        "--allowedTools",
        TOOL_PREFIX.rstrip("_"),
    ]
    if model:
        cmd += ["--model", model]
    workdir.mkdir(parents=True, exist_ok=True)
    return subprocess.run(cmd, cwd=workdir, env=_env()).returncode


def complete(prompt: str, system: str, model: str, claude: str = "claude", timeout: int = 180) -> str:
    """A single tool-less completion, for the simulated person and the referral judge."""
    cmd = [
        claude,
        "-p",
        prompt,
        "--model",
        model,
        "--system-prompt",
        system,
        "--setting-sources",
        "",
        "--tools",
        "",
        "--strict-mcp-config",
        "--mcp-config",
        '{"mcpServers":{}}',
        "--output-format",
        "json",
        "--max-turns",
        "1",
        "--no-session-persistence",
    ]
    proc = subprocess.run(cmd, env=_env(), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    try:
        return json.loads(proc.stdout).get("result") or ""
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"claude -p failed: {proc.stderr[-500:] or proc.stdout[-500:]}") from exc
