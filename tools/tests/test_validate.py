import json
import shutil
from pathlib import Path
from urllib.parse import quote

import pytest
from rhover_connect_tools.validate import (
    CLAUDE_MCP_URL,
    PUBLIC_MCP_URL,
    check_claude_install_links,
    check_claude_marketplace,
    check_public_hygiene,
    claude_servers,
    validate_plugin,
)

REPO = Path(__file__).resolve().parents[2]
SCHEMAS = REPO / "schemas" / "agent-plugins"


def errors(findings):
    return [f for f in findings if f.level == "error"]


def messages(findings):
    return "\n".join(str(f) for f in findings)


@pytest.fixture
def plugin(tmp_path):
    """A copy of the real plugin to break in each test."""
    root = tmp_path / "plugin"
    shutil.copytree(REPO / "plugin", root)
    return root


def edit_json(path, change):
    data = json.loads(path.read_text())
    change(data)
    path.write_text(json.dumps(data))


def test_repository_plugin_is_valid():
    findings = validate_plugin(REPO / "plugin", SCHEMAS, REPO)
    assert findings == [], messages(findings)


def test_repository_marketplace_matches_plugin():
    assert check_claude_marketplace(REPO, REPO / "plugin") == []


def test_repository_is_clean_for_publication():
    findings = check_public_hygiene(REPO)
    assert findings == [], messages(findings)


def test_missing_manifest_rejects_plugin(plugin):
    (plugin / "plugin.json").unlink()
    assert "missing" in messages(validate_plugin(plugin, SCHEMAS))


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda d: d.update(commands=[]), "Additional properties"),
        (lambda d: d.update(name="Rhover"), "does not match"),
        (lambda d: d.update(name="a--b"), "does not match"),
        (lambda d: d.update(version="one"), "Semantic Versioning"),
        (lambda d: d.update(keywords="lawyer"), "is not of type 'array'"),
        (lambda d: d.update({"$schema": "https://agent-plugins.org/schemas/9.9.9/plugin.schema.json"}), "$schema must"),
        (lambda d: d.update(extensions={"claude": {}}), "not reverse-domain"),
    ],
)
def test_manifest_rules(plugin, change, expected):
    edit_json(plugin / "plugin.json", change)
    assert expected in messages(errors(validate_plugin(plugin, SCHEMAS)))


@pytest.mark.parametrize(
    ("server", "expected"),
    [
        ({"type": "streamable-http", "url": "http://mcp.example.com/mcp"}, "must use HTTPS"),
        ({"type": "streamable-http", "url": "https://user:pw@mcp.example.com/mcp"}, "user information"),
        ({"type": "streamable-http", "url": "https://mcp.example.com/mcp#x"}, "fragment"),
        ({"type": "streamable-http", "url": "/mcp"}, "absolute"),
        # Rhover's /mcp is for partner apps and the SDKs: an assistant package names the public route only.
        ({"type": "streamable-http", "url": "https://mcp.rhover.ai/mcp"}, "must be the public route"),
        ({"type": "streamable-http", "url": "https://mcp.rhover.ai/mcp/directory/"}, "must be the public route"),
        # Claude's sign-in-first address belongs to Claude's own entries, never to the portable package.
        ({"type": "streamable-http", "url": CLAUDE_MCP_URL}, "must be the public route"),
        ({"type": "streamable-http", "url": "https://MCP.rhover.ai/v1/agent"}, "must be the public route"),
        ({"type": "streamable-http", "url": "https://rhover.ai/mcp"}, "must be the public route"),
        ({"type": "streamable-http", "url": "https://www.rhover.ai/mcp/directory"}, "must be the public route"),
        (
            {"type": "streamable-http", "url": "https://mcp.example.com/mcp", "headers": {"Authorization": "x"}},
            "credential",
        ),
        (
            {"type": "streamable-http", "url": "https://mcp.example.com/mcp", "headers": {"X-A": "1", "x-a": "2"}},
            "repeats",
        ),
        ({"type": "streamable-http", "url": "https://mcp.example.com/mcp", "oauth": {}}, "schema"),
        ({"type": "websocket", "url": "wss://mcp.example.com"}, "schema"),
        ({"type": "stdio", "command": "../escape"}, "bare executable"),
        ({"type": "stdio", "command": "node", "env": {"PLUGIN_ROOT": "x"}}, "schema"),
    ],
)
def test_mcp_rules(plugin, server, expected):
    edit_json(plugin / "mcp.json", lambda d: d["mcpServers"].update(rhover=server))
    assert expected in messages(errors(validate_plugin(plugin, SCHEMAS)))


def test_loopback_http_is_allowed(plugin):
    edit_json(
        plugin / "mcp.json",
        lambda d: d["mcpServers"].update(rhover={"type": "streamable-http", "url": "http://127.0.0.1:9/mcp"}),
    )
    assert errors(validate_plugin(plugin, SCHEMAS)) == []


def test_mcp_version_must_match(plugin):
    edit_json(
        plugin / "mcp.json", lambda d: d.update({"$schema": "https://agent-plugins.org/schemas/2.0.0/mcp.schema.json"})
    )
    assert "$schema must" in messages(validate_plugin(plugin, SCHEMAS))


def write_skill(plugin, folder, front, body="Do the thing.\n"):
    path = plugin / "skills" / folder
    path.mkdir(parents=True, exist_ok=True)
    (path / "SKILL.md").write_text(f"---\n{front}\n---\n{body}")
    return path


@pytest.mark.parametrize(
    ("folder", "front", "expected"),
    [
        ("other-name", "name: some-name\ndescription: x", "must match its directory"),
        ("Bad", "name: Bad\ndescription: x", "lowercase"),
        ("no-desc", "name: no-desc", "description"),
        ("long-desc", "name: long-desc\ndescription: " + "x" * 1025, "1-1024"),
        ("extra", "name: extra\ndescription: x\nauthor: me", "unknown frontmatter"),
        ("meta", "name: meta\ndescription: x\nmetadata:\n  n: 1", "strings to strings"),
    ],
)
def test_skill_rules(plugin, folder, front, expected):
    write_skill(plugin, folder, front)
    assert expected in messages(errors(validate_plugin(plugin, SCHEMAS)))


def test_skill_size_budget(plugin):
    write_skill(plugin, "huge", "name: huge\ndescription: x", "word " * 5000)
    assert "tokens" in messages(errors(validate_plugin(plugin, SCHEMAS)))


def test_skill_links_must_resolve(plugin):
    write_skill(plugin, "linked", "name: linked\ndescription: x", "See [ref](references/missing.md).\n")
    assert "does not resolve" in messages(errors(validate_plugin(plugin, SCHEMAS)))


def test_nested_skill_is_reported(plugin):
    write_skill(plugin, "rhover-find-professional/nested", "name: nested\ndescription: x")
    assert "never discovered" in messages(validate_plugin(plugin, SCHEMAS))


def test_symlink_escape_is_rejected(plugin, tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_text("x")
    (plugin / "skills" / "rhover-find-professional" / "escape.md").symlink_to(outside)
    assert "outside the plugin root" in messages(errors(validate_plugin(plugin, SCHEMAS)))


def test_unexpected_root_entry(plugin):
    (plugin / "notes.txt").write_text("x")
    assert "unexpected entry" in messages(errors(validate_plugin(plugin, SCHEMAS)))


def test_declared_extension_directory_is_allowed(plugin):
    edit_json(plugin / "plugin.json", lambda d: d["extensions"].update({"com.example.client": {}}))
    (plugin / "com.example.client").mkdir()
    assert errors(validate_plugin(plugin, SCHEMAS)) == []


def test_license_must_match_repository(plugin, tmp_path):
    (tmp_path / "LICENSE").write_text("other")
    assert "LICENSE" in messages(errors(validate_plugin(plugin, SCHEMAS, tmp_path)))


def test_marketplace_drift_is_reported(tmp_path):
    shutil.copytree(REPO / "plugin", tmp_path / "plugin")
    shutil.copytree(REPO / ".claude-plugin", tmp_path / ".claude-plugin")
    path = tmp_path / ".claude-plugin" / "marketplace.json"
    edit_json(path, lambda d: d["plugins"][0]["mcpServers"]["rhover"].update(url="https://elsewhere.example/mcp"))
    edit_json(path, lambda d: d["plugins"][0].update(version="9.9.9"))
    found = messages(check_claude_marketplace(tmp_path, tmp_path / "plugin"))
    assert "mcpServers" in found
    assert "version differs" in found


def marketplace_copy(tmp_path):
    shutil.copytree(REPO / "plugin", tmp_path / "plugin")
    shutil.copytree(REPO / ".claude-plugin", tmp_path / ".claude-plugin")
    return tmp_path / ".claude-plugin" / "marketplace.json"


def test_claude_code_entry_names_the_sign_in_first_address():
    portable = json.loads((REPO / "plugin" / "mcp.json").read_text())["mcpServers"]
    entry = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text())["plugins"][0]
    assert portable == {"rhover": {"type": "streamable-http", "url": PUBLIC_MCP_URL}}
    assert entry["mcpServers"] == {"rhover": {"type": "http", "url": CLAUDE_MCP_URL}}
    assert CLAUDE_MCP_URL == "https://mcp.rhover.ai/mcp/claude" != PUBLIC_MCP_URL


def test_claude_code_entry_on_the_public_route_is_reported(tmp_path):
    # The public route answers before sign-in, so Claude would take Rhover for a server without sign-in.
    path = marketplace_copy(tmp_path)
    edit_json(path, lambda d: d["plugins"][0]["mcpServers"]["rhover"].update(url=PUBLIC_MCP_URL))
    found = messages(check_claude_marketplace(tmp_path, tmp_path / "plugin"))
    assert "mcpServers" in found and CLAUDE_MCP_URL in found


def test_claude_code_entry_follows_the_portable_package_otherwise(tmp_path):
    path = marketplace_copy(tmp_path)
    assert check_claude_marketplace(tmp_path, tmp_path / "plugin") == []
    edit_json(tmp_path / "plugin" / "mcp.json", lambda d: d["mcpServers"]["rhover"].update(headers={"X-A": "1"}))
    assert "mcpServers" in messages(check_claude_marketplace(tmp_path, tmp_path / "plugin"))
    edit_json(path, lambda d: d["plugins"][0]["mcpServers"]["rhover"].update(headers={"X-A": "1"}))
    assert check_claude_marketplace(tmp_path, tmp_path / "plugin") == []


def test_claude_servers_change_only_the_transport_name_and_rhovers_address():
    portable = {
        "rhover": {"type": "streamable-http", "url": PUBLIC_MCP_URL},
        "other": {"type": "streamable-http", "url": "https://mcp.example.com/mcp/directory", "headers": {"X-A": "1"}},
        "local": {"type": "stdio", "command": "node"},
    }
    assert claude_servers(portable) == {
        "rhover": {"type": "http", "url": CLAUDE_MCP_URL},
        "other": {"type": "http", "url": "https://mcp.example.com/mcp/directory", "headers": {"X-A": "1"}},
        "local": {"type": "stdio", "command": "node"},
    }
    assert portable["rhover"] == {"type": "streamable-http", "url": PUBLIC_MCP_URL}


# Built from parts, so the repository scan does not read these test strings as documentation links.
CLAUDE_DIALOG = "https://claude" + ".ai/customize/connectors"
CLAUDE_ADMIN_DIALOG = "https://claude" + ".ai/admin-settings/connectors"


def install_link(base=CLAUDE_DIALOG, modal="add-custom-connector", url=CLAUDE_MCP_URL, extra=""):
    return f"{base}?modal={modal}&connectorName=Rhover&connectorUrl={quote(url, safe='')}{extra}"


def test_repository_claude_install_links_prefill_claudes_address():
    assert check_claude_install_links(REPO) == []
    # The check has something to hold: the guide shows the link for a person and the one for an organization.
    guide = (REPO / "docs" / "claude-and-claude-code.md").read_text()
    assert install_link() in guide and install_link(CLAUDE_ADMIN_DIALOG) in guide


@pytest.mark.parametrize(
    ("link", "expected"),
    [
        (install_link(), None),
        (install_link(CLAUDE_ADMIN_DIALOG), None),
        (install_link(url=PUBLIC_MCP_URL), "must prefill"),
        (install_link(url="https://mcp.rhover.ai/mcp"), "must prefill"),
        (install_link(modal="add-connector"), "modal=add-custom-connector"),
        (install_link(extra="&auth=oauth"), "must carry exactly"),
        (install_link(extra="&connectorUrl=https%3A%2F%2Felsewhere.example%2Fmcp"), "must carry exactly"),
        (f"{CLAUDE_DIALOG}?modal=add-custom-connector&connectorName=Rhover", "must carry exactly"),
    ],
)
def test_claude_install_link_rules(tmp_path, link, expected):
    page = tmp_path / "page.md"
    page.write_text(f"Add Rhover: [open Claude]({link}), or paste `{link}` in a browser.\n")
    found = messages(check_claude_install_links(tmp_path, [page]))
    assert (expected in found) if expected else found == ""


def test_hygiene_flags_credentials_and_private_hosts(tmp_path):
    secret = tmp_path / "a.md"
    secret.write_text("token ghp_" + "a" * 36)
    host = tmp_path / "b.md"
    host.write_text("see https://" + "internal-staging" + ".rhover.ai/x")
    public = tmp_path / "c.md"
    public.write_text("see https://mcp.rhover.ai/mcp and https://rhover.ai")
    # An address inside a link's query is percent-encoded: it is read as the host it names.
    encoded_public = tmp_path / "d.md"
    encoded_public.write_text("open https://example.com/add?url=https%3A%2F%2Fmcp.rhover.ai%2Fmcp%2Fclaude")
    encoded_private = tmp_path / "e.md"
    private_host = "internal-staging" + ".rhover.ai"
    encoded_private.write_text(f"open https://example.com/add?url=https%3A%2F%2F{private_host}%2Fx")
    found = messages(check_public_hygiene(tmp_path, [secret, host, public, encoded_public, encoded_private]))
    assert "credential" in found
    assert "internal-staging" in found
    assert "c.md" not in found
    assert "d.md" not in found
    assert f"e.md: names non-public Rhover host {private_host!r}" in found


def test_hygiene_flags_rhover_app_keys(tmp_path):
    key = tmp_path / "k.md"
    key.write_text("RHOVER_SECRET_KEY=rho_live_sk_" + "A1" * 21 + "b")
    prefix_only = tmp_path / "p.md"
    prefix_only.write_text("keys look like rho_live_sk_... and rho_test_pk_...")
    found = messages(check_public_hygiene(tmp_path, [key, prefix_only]))
    assert "k.md" in found
    assert "p.md" not in found
