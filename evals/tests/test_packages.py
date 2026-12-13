"""The assembled packages: every assistant entry point reaches Rhover one way, and promises only what it serves.

These build the packages the way a host receives them (the portable plugin, the Claude Code plugin the
evaluations load, the ChatGPT and Codex marketplace entry and the OpenAI submission ZIP) and hold them to the
recorded public route: one address, no role chosen in chat, no separate approval link, no tool the route lacks.
"""

import json
import re
import zipfile
from pathlib import Path

import pytest
from rhover_connect_tools import openai_submission
from rhover_connect_tools.validate import PUBLIC_MCP_URL
from rhover_evals import FIXTURES
from rhover_evals.claude import build_plugin, marketplace_entry

REPO = Path(__file__).resolve().parents[2]
PLUGIN = REPO / "plugin"
TOOLS = {t["name"] for t in json.loads((FIXTURES / "tools.json").read_text())["tools"]}
SKILLS = sorted(p.name for p in (PLUGIN / "skills").iterdir() if (p / "SKILL.md").is_file())
# What the plugin told assistants to do before Rhover's sign-in became one visit on one public route.
RETIRED = (
    "actingAs",
    "assistant.connection.prepare",
    "assistant.authority.renew",
    "introduction.open",
    "introduction.stop",
    "introduction.card",
    "statusUrl",
    "reviewUrl",
)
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


def test_every_assistant_entry_point_names_the_one_public_address(tmp_path, openai_zip):
    portable = json.loads((PLUGIN / "mcp.json").read_text())["mcpServers"]
    assert [s["url"] for s in portable.values()] == [PUBLIC_MCP_URL]
    claude_code = marketplace_entry()["mcpServers"]
    assert [s["url"] for s in claude_code.values()] == [PUBLIC_MCP_URL]
    chatgpt = json.loads((REPO / ".agents" / "plugins" / "marketplace.json").read_text())["plugins"]
    assert [p["source"]["path"] for p in chatgpt] == ["./plugin"]  # ChatGPT and Codex read plugin/mcp.json itself
    submitted = json.loads(openai_zip["mcp.json"])["mcpServers"]
    assert [s["url"] for s in submitted.values()] == [PUBLIC_MCP_URL]
    # The plugin the evaluations load is the Claude Code entry with only the address swapped for the simulator.
    built = build_plugin(tmp_path / "p", "http://127.0.0.1:9/mcp/directory", with_skills=True)
    manifest = json.loads((built / ".claude-plugin" / "plugin.json").read_text())
    assert list(manifest["mcpServers"]) == list(claude_code)
    assert sorted(p.name for p in (built / "skills").iterdir()) == SKILLS


def test_openai_package_asks_for_the_owners_scopes_and_no_profile(openai_zip):
    server = next(iter(json.loads(openai_zip["mcp.json"])["mcpServers"].values()))
    auth = server["extensions"]["com.openai"]["auth"]
    assert auth["defaultScopes"] == ["openid", "email", "offline_access"]
    assert auth["client"] == {"mode": "cimd"} and "profile" not in json.dumps(auth)


def test_shipped_instructions_name_only_tools_the_public_route_lists(openai_zip):
    assert sorted(n.split("/")[1] for n in openai_zip if n.startswith("skills/")) == SKILLS
    for name, text in openai_zip.items():
        assert tool_names(text) <= TOOLS, (name, sorted(tool_names(text) - TOOLS))
        assert [word for word in RETIRED if word in text] == [], name
    review = json.loads(openai_zip["plugin.json"])["extensions"]["com.openai"]["review"]["test_cases"]
    for case in review["positive"]:
        triggered = {t.strip() for t in case["tools_triggered"].split(",")}
        assert triggered <= TOOLS, sorted(triggered - TOOLS)


def test_no_shipped_instruction_picks_a_role_or_promises_a_second_link(openai_zip):
    skills = {n: t for n, t in openai_zip.items() if n.startswith("skills/")}
    for name, text in skills.items():
        lowered = text.lower()
        # The connection is one visit on Rhover's page: no skill hands out, or waits for, an approval link.
        assert "no separate approval link" in lowered, name
        assert not re.search(r"give (?:the person |them )?(?:the|its|a) (?:rhover )?link to choose allow", lowered), (
            name
        )
    for name in ("skills/rhover-find-professional/SKILL.md", "skills/rhover-incoming-requests/SKILL.md"):
        assert "never ask for, state or choose" in skills[name].lower(), name
    lawyer = skills["skills/rhover-incoming-requests/SKILL.md"]
    assert "assistant.authority.get" in lawyer and "notOffered" in lawyer and "needsApproval" in lawyer
    assert "Never say you accepted or can accept" in lawyer and "never ask for card details" in lawyer
    listing = json.loads(openai_zip["plugin.json"])["extensions"]["com.openai"]["interface"]
    assert "only on Rhover's website" in listing["longDescription"]
    assert "never chosen in chat" in listing["longDescription"]


def test_public_documents_keep_the_partner_address_apart():
    """Where a public document names Rhover's /mcp address without /directory, it says it is for partner apps."""
    bare = re.compile(r"https://mcp\.rhover\.ai/mcp(?!/directory)\b")
    for path in (REPO / "README.md", REPO / "docs" / "chatgpt-and-codex.md"):
        for paragraph in path.read_text().split("\n\n"):
            if bare.search(paragraph):
                assert "partner" in paragraph, (path.name, paragraph[:120])
    for path in sorted(PLUGIN.rglob("*")):
        if path.is_file() and path.suffix in (".md", ".json"):
            assert not bare.search(path.read_text()), path.name
