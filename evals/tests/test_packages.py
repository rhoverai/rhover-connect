"""The assembled packages: every assistant entry point reaches Rhover's one directory, and promises only what it serves.

These build the packages the way a host receives them (the portable plugin, the Claude Code plugin the
evaluations load, the ChatGPT and Codex marketplace entry and the OpenAI submission ZIP) and hold them to the
recorded public route: its address, or for Claude the sign-in-first address of the same directory, and no tool
the route lacks.
"""

import json
import re
import zipfile
from pathlib import Path

import pytest
from rhover_connect_tools import openai_submission
from rhover_connect_tools.validate import CLAUDE_MCP_URL, PUBLIC_MCP_URL, claude_servers
from rhover_evals import FIXTURES
from rhover_evals.claude import build_plugin, marketplace_entry

REPO = Path(__file__).resolve().parents[2]
PLUGIN = REPO / "plugin"
TOOLS = {t["name"] for t in json.loads((FIXTURES / "tools.json").read_text())["tools"]}
SKILLS = sorted(p.name for p in (PLUGIN / "skills").iterdir() if (p / "SKILL.md").is_file())
TOOL_NAME = re.compile(r"`([a-z]+(?:\.[a-z_]+)+)`")
NOT_TOOLS = {"next.url", "plugin.json", "mcp.json", "client.mode"}


def tool_names(text: str) -> set[str]:
    families = {name.split(".")[0] for name in TOOLS} | {"introduction", "assistant", "request", "client"}
    found = {m for m in TOOL_NAME.findall(text) if m.split(".")[0] in families}
    return {m for m in found if m not in NOT_TOOLS and not m.endswith((".md", ".json", ".toml"))}


@pytest.fixture(scope="module")
def openai_zip(tmp_path_factory):
    path = openai_submission.build(REPO, tmp_path_factory.mktemp("openai"))
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name).decode() for name in archive.namelist() if name.endswith((".json", ".md"))}


def test_every_assistant_entry_point_names_its_address_of_the_one_directory(tmp_path, openai_zip):
    portable = json.loads((PLUGIN / "mcp.json").read_text())["mcpServers"]
    assert [s["url"] for s in portable.values()] == [PUBLIC_MCP_URL]
    # Claude alone asks for sign-in first: its entry is the portable one with only Rhover's address changed.
    claude_code = marketplace_entry()["mcpServers"]
    assert [s["url"] for s in claude_code.values()] == [CLAUDE_MCP_URL]
    assert claude_code == claude_servers(portable)
    chatgpt = json.loads((REPO / ".agents" / "plugins" / "marketplace.json").read_text())["plugins"]
    assert [p["source"]["path"] for p in chatgpt] == ["./plugin"]  # ChatGPT and Codex read plugin/mcp.json itself
    submitted = json.loads(openai_zip["mcp.json"])["mcpServers"]
    assert [s["url"] for s in submitted.values()] == [PUBLIC_MCP_URL]
    # The plugin the evaluations load is the Claude Code entry with only the address swapped for the simulator.
    built = build_plugin(tmp_path / "p", "http://127.0.0.1:9/mcp/directory", with_skills=True)
    manifest = json.loads((built / ".claude-plugin" / "plugin.json").read_text())
    assert list(manifest["mcpServers"]) == list(claude_code)
    assert sorted(p.name for p in (built / "skills").iterdir()) == SKILLS


def test_skills_that_start_with_the_guide_allow_for_a_host_that_asks_for_sign_in_first():
    # At Claude's address no tool answers before sign-in, the guide included. A skill that starts with the
    # guide says so, in the one copy every host loads, and no longer says the guide always answers first.
    for name in ("rhover-find-professional", "rhover-get-started"):
        text = (PLUGIN / "skills" / name / "SKILL.md").read_text()
        (step,) = [line for line in text.splitlines() if line.startswith("1.") and "Call `introduction.guide`" in line]
        assert "here this app offers Rhover's tools before the person connects" in step, name
        assert "Where the app asks for sign-in first" in step, name
        assert "only Rhover tool that answers before the person connects." not in text, name
        assert "it needs no sign-in and returns" not in text, name


def test_openai_package_asks_for_the_owners_scopes_and_no_profile(openai_zip):
    server = next(iter(json.loads(openai_zip["mcp.json"])["mcpServers"].values()))
    auth = server["extensions"]["com.openai"]["auth"]
    assert auth["defaultScopes"] == ["openid", "email", "offline_access"]
    assert auth["client"] == {"mode": "cimd"} and "profile" not in json.dumps(auth)


def test_shipped_instructions_name_only_tools_the_public_route_lists(openai_zip):
    assert sorted(n.split("/")[1] for n in openai_zip if n.startswith("skills/")) == SKILLS
    for name, text in openai_zip.items():
        assert tool_names(text) <= TOOLS, (name, sorted(tool_names(text) - TOOLS))
    review = json.loads(openai_zip["plugin.json"])["extensions"]["com.openai"]["review"]["test_cases"]
    for case in review["positive"]:
        triggered = {t.strip() for t in case["tools_triggered"].split(",")}
        assert triggered <= TOOLS, sorted(triggered - TOOLS)
