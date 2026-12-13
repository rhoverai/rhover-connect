import json
import shutil
from pathlib import Path

import pytest
from rhover_connect_tools.validate import (
    check_claude_marketplace,
    check_public_hygiene,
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


def test_hygiene_flags_credentials_and_private_hosts(tmp_path):
    secret = tmp_path / "a.md"
    secret.write_text("token ghp_" + "a" * 36)
    host = tmp_path / "b.md"
    host.write_text("see https://" + "internal-staging" + ".rhover.ai/x")
    public = tmp_path / "c.md"
    public.write_text("see https://mcp.rhover.ai/mcp and https://rhover.ai")
    found = messages(check_public_hygiene(tmp_path, [secret, host, public]))
    assert "credential" in found
    assert "internal-staging" in found
    assert "c.md" not in found


def test_hygiene_flags_rhover_app_keys(tmp_path):
    key = tmp_path / "k.md"
    key.write_text("RHOVER_SECRET_KEY=rho_live_sk_" + "A1" * 21 + "b")
    prefix_only = tmp_path / "p.md"
    prefix_only.write_text("keys look like rho_live_sk_... and rho_test_pk_...")
    found = messages(check_public_hygiene(tmp_path, [key, prefix_only]))
    assert "k.md" in found
    assert "p.md" not in found
