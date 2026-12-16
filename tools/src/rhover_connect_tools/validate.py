"""Conformance validation for the Agent Plugin in this repository.

The Agent Plugins 1.0.0 JSON Schemas are the machine-readable floor; the
specification's prose adds rules the schemas cannot express (URL forms, path
containment, discovery, version agreement, no secrets). This module checks
both, plus the Agent Skills frontmatter rules and this repository's own
packaging policy. ``skills-ref validate`` runs separately in CI as the Agent
Skills reference check.

References (read 2026-12-04):
- https://agent-plugins.org/specification (Spec Version 1.0.0)
- https://agentskills.io/specification

When the manifest carries OpenAI listing data (``extensions["com.openai"]``),
``openai_listing`` also holds it to the public-directory limits, and the
repository marketplace for ChatGPT desktop and Codex is checked beside the
Claude Code one. Claude's own entries (the Claude Code marketplace entry and
any link to Claude's Add custom connector dialog) are held to Claude's
sign-in-first address; every other package stays on the public route.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

import yaml
from jsonschema import Draft202012Validator

SPEC_VERSION = "1.0.0"
SCHEMA_BASE = "https://agent-plugins.org/schemas"
PLUGIN_SCHEMA_ID = f"{SCHEMA_BASE}/{SPEC_VERSION}/plugin.schema.json"
MCP_SCHEMA_ID = f"{SCHEMA_BASE}/{SPEC_VERSION}/mcp.schema.json"
SCHEMA_FILES = ("plugin.schema.json", "mcp.schema.json")

# Agent Skills limits and guidance (https://agentskills.io/specification).
SKILL_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SKILL_FIELDS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
SKILL_MAX_LINES = 500
SKILL_MAX_BODY_TOKENS = 5000
SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?$"
)
HEADER_NAME = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
SECRET_NAME = re.compile(r"(auth|token|secret|password|passwd|cookie|api[-_]?key|credential)", re.I)
REVERSE_DOMAIN = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")
# Top-level entries this repository allows in the plugin root besides the
# fixed component locations and declared extension namespaces.
PLUGIN_ROOT_EXTRAS = {"README.md", "LICENSE"}

# Public-repository hygiene: credential shapes that must never be committed,
# and the only Rhover hostnames public files may name.
SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bsk_(live|test)_[A-Za-z0-9]{16,}\b"),
    # Rhover Connect app keys (D-283). Tests and examples make keys up at run time.
    re.compile(r"\brho_(live|test)_(sk|pk)_[0-9A-Za-z]{43}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abpr]-[A-Za-z0-9-]{10,}\b"),
]
RHOVER_HOST = re.compile(r"\b((?:[a-z0-9-]+\.)*rhover\.ai)\b", re.I)
PUBLIC_RHOVER_HOSTS = {"rhover.ai", "www.rhover.ai", "mcp.rhover.ai"}
# Rhover serves assistants on one public route. The same host's /mcp is for partner apps and the SDKs: it
# follows a partner's or a staff member's grant and carries tools no assistant package may reach.
RHOVER_MCP_HOST = "mcp.rhover.ai"
PUBLIC_MCP_URL = f"https://{RHOVER_MCP_HOST}/mcp/directory"
# Claude reads a server's sign-in method from how it answers. The public route answers before sign-in, so
# Claude takes it for a server without sign-in. Claude's own entries therefore name the sign-in-first entry
# to the same directory: the same tools and the same account rules, with sign-in asked for before anything else.
CLAUDE_MCP_URL = f"https://{RHOVER_MCP_HOST}/mcp/claude"
# Claude's documented link to its Add custom connector dialog and the only parameters it takes
# (https://claude.com/docs/connectors/building/directory-vs-custom, read 2026-12-15).
CLAUDE_INSTALL_LINK = re.compile(r"https://claude\.ai/(?:customize|admin-settings)/connectors\?[^\s<>)\]`\"']+")
CLAUDE_INSTALL_PARAMS = ("modal", "connectorName", "connectorUrl")


@dataclass(frozen=True)
class Finding:
    path: str
    message: str
    level: str = "error"

    def __str__(self) -> str:
        return f"{self.level}: {self.path}: {self.message}"


def load_schemas(schemas_dir: Path) -> dict[str, dict]:
    """Return the vendored canonical schemas keyed by their $id."""
    schemas = {}
    for name in SCHEMA_FILES:
        schema = json.loads((schemas_dir / SPEC_VERSION / name).read_text())
        Draft202012Validator.check_schema(schema)
        schemas[schema["$id"]] = schema
    return schemas


def _rel(root: Path, path: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _within(root: Path, path: Path) -> bool:
    return path.resolve().is_relative_to(root.resolve())


def _schema_errors(schema: dict, document: object, where: str) -> list[Finding]:
    validator = Draft202012Validator(schema)
    findings = []
    for error in sorted(validator.iter_errors(document), key=lambda e: list(e.absolute_path)):
        pointer = "/".join(str(p) for p in error.absolute_path) or "(root)"
        findings.append(Finding(where, f"schema: {pointer}: {error.message}"))
    return findings


def _read_json(root: Path, name: str) -> tuple[object | None, list[Finding]]:
    path = root / name
    if not _within(root, path):
        return None, [Finding(name, "resolves outside the plugin root")]
    if not path.is_file():
        return None, [Finding(name, "is not a regular file")]
    try:
        return json.loads(path.read_text(encoding="utf-8")), []
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, [Finding(name, f"is not valid UTF-8 JSON: {exc}")]


def check_manifest(root: Path, schemas: dict[str, dict]) -> tuple[dict | None, list[Finding]]:
    """Spec section 5: plugin.json location, closed schema, name and version."""
    if not (root / "plugin.json").exists():
        return None, [Finding("plugin.json", "missing: a plugin MUST include plugin.json at its root")]
    manifest, findings = _read_json(root, "plugin.json")
    if findings:
        return None, findings
    if not isinstance(manifest, dict):
        return None, [Finding("plugin.json", "must contain a top-level JSON object")]
    declared = manifest.get("$schema")
    if declared != PLUGIN_SCHEMA_ID:
        findings.append(Finding("plugin.json", f"$schema must be {PLUGIN_SCHEMA_ID}, got {declared!r}"))
        return manifest, findings
    findings += _schema_errors(schemas[PLUGIN_SCHEMA_ID], manifest, "plugin.json")
    version = manifest.get("version")
    if not isinstance(version, str) or not SEMVER.match(version):
        findings.append(Finding("plugin.json", f"version must be Semantic Versioning, got {version!r}"))
    extensions = manifest.get("extensions", {})
    if isinstance(extensions, dict):
        for namespace in extensions:
            if not REVERSE_DOMAIN.match(namespace):
                findings.append(Finding("plugin.json", f"extension namespace {namespace!r} is not reverse-domain"))
    return manifest, findings


def _check_remote_url(url: str, where: str) -> list[Finding]:
    """Spec 7.2.1: absolute http(s), no userinfo or fragment, HTTPS off loopback."""
    parts = urlsplit(url)
    findings = []
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return [Finding(where, f"url must be an absolute HTTP or HTTPS URL: {url!r}")]
    if parts.username is not None or parts.password is not None:
        findings.append(Finding(where, "url must not contain user information"))
    if parts.fragment or url.endswith("#"):
        findings.append(Finding(where, "url must not contain a fragment"))
    if parts.scheme == "http" and not _is_loopback(parts.hostname):
        findings.append(Finding(where, "non-loopback endpoints must use HTTPS"))
    return findings


def _check_public_route(url: str, where: str) -> list[Finding]:
    """A package for assistants reaches Rhover only through its public route."""
    if not RHOVER_HOST.fullmatch(urlsplit(url).hostname or "") or url == PUBLIC_MCP_URL:
        return []
    return [
        Finding(
            where, f"Rhover's server in an assistant package must be the public route {PUBLIC_MCP_URL}, not {url!r}"
        )
    ]


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _check_headers(headers: dict, where: str) -> list[Finding]:
    findings = []
    seen: set[str] = set()
    for name, value in headers.items():
        if not HEADER_NAME.match(name):
            findings.append(Finding(where, f"header name {name!r} is not a valid HTTP field name"))
        if name.lower() in seen:
            findings.append(Finding(where, f"header {name!r} repeats under different casing"))
        seen.add(name.lower())
        if any(ch in value for ch in "\r\n\0"):
            findings.append(Finding(where, f"header {name!r} value is not a valid HTTP field value"))
        if SECRET_NAME.search(name):
            findings.append(Finding(where, f"header {name!r} looks like a credential; plugins MUST NOT embed secrets"))
    return findings


def _check_stdio(root: Path, server: dict, where: str) -> list[Finding]:
    findings = []
    command = server.get("command", "")
    if command.startswith("./"):
        target = root / command
        if not _within(root, target):
            findings.append(Finding(where, "command resolves outside the plugin root"))
    elif "/" in command or "\\" in command or any(ch.isspace() for ch in command):
        findings.append(Finding(where, "command must be one bare executable name or a ./ plugin path"))
    cwd = server.get("cwd")
    if isinstance(cwd, str) and cwd.startswith("./") and not _within(root, root / cwd):
        findings.append(Finding(where, "cwd resolves outside the plugin root"))
    for key in server.get("env", {}):
        if SECRET_NAME.search(key):
            findings.append(Finding(where, f"env {key!r} looks like a credential; plugins MUST NOT embed secrets"))
    return findings


def check_mcp(root: Path, schemas: dict[str, dict], manifest: dict | None) -> list[Finding]:
    """Spec 7.2: mcp.json at the root, closed variants, version match, URL and header rules."""
    path = root / "mcp.json"
    if not path.exists() and not path.is_symlink():
        return []
    config, findings = _read_json(root, "mcp.json")
    if findings:
        return findings
    if not isinstance(config, dict):
        return [Finding("mcp.json", "must contain a top-level JSON object")]
    declared = config.get("$schema")
    if declared != MCP_SCHEMA_ID:
        return [Finding("mcp.json", f"$schema must be {MCP_SCHEMA_ID}, got {declared!r}")]
    if manifest is not None and manifest.get("$schema") != PLUGIN_SCHEMA_ID:
        findings.append(Finding("mcp.json", "targets a different Agent Plugins version than plugin.json"))
    findings += _schema_errors(schemas[MCP_SCHEMA_ID], config, "mcp.json")
    servers = config.get("mcpServers")
    if not isinstance(servers, dict):
        return findings
    for name, server in servers.items():
        where = f"mcp.json: mcpServers.{name}"
        if not isinstance(server, dict):
            continue
        kind = server.get("type")
        if kind in ("streamable-http", "sse") and isinstance(server.get("url"), str):
            findings += _check_remote_url(server["url"], where)
            findings += _check_public_route(server["url"], where)
            findings += _check_headers(server.get("headers", {}), where)
            if kind == "sse":
                findings.append(Finding(where, "uses the deprecated HTTP+SSE transport", "warning"))
        elif kind == "stdio":
            findings += _check_stdio(root, server, where)
    return findings


def parse_skill(path: Path) -> tuple[dict | None, str, list[str]]:
    """Split SKILL.md into (frontmatter, body, problems)."""
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return None, text, ["must start with YAML frontmatter delimited by ---"]
    end = text.find("\n---\n", 4)
    if end < 0:
        return None, text, ["frontmatter is not closed with ---"]
    try:
        front = yaml.safe_load(text[4:end])
    except yaml.YAMLError as exc:
        return None, text, [f"frontmatter is not valid YAML: {exc}"]
    if not isinstance(front, dict):
        return None, text, ["frontmatter must be a mapping"]
    return front, text[end + 5 :], []


def check_skill(root: Path, skill_dir: Path) -> list[Finding]:
    """Agent Skills specification rules for one discovered skill."""
    where = _rel(root, skill_dir / "SKILL.md")
    front, body, problems = parse_skill(skill_dir / "SKILL.md")
    findings = [Finding(where, p) for p in problems]
    if front is None:
        return findings
    for key in sorted(set(front) - SKILL_FIELDS):
        findings.append(Finding(where, f"unknown frontmatter field {key!r}"))
    name = front.get("name")
    if not isinstance(name, str) or not 1 <= len(name) <= 64 or not SKILL_NAME.match(name):
        findings.append(Finding(where, f"name {name!r} must be 1-64 lowercase letters, digits and single hyphens"))
    elif name != skill_dir.name:
        findings.append(Finding(where, f"name {name!r} must match its directory {skill_dir.name!r}"))
    description = front.get("description")
    if not isinstance(description, str) or not 1 <= len(description.strip()) <= 1024:
        findings.append(Finding(where, "description must be 1-1024 characters"))
    compatibility = front.get("compatibility")
    if compatibility is not None and (not isinstance(compatibility, str) or not 1 <= len(compatibility) <= 500):
        findings.append(Finding(where, "compatibility must be 1-500 characters"))
    metadata = front.get("metadata")
    if metadata is not None and (
        not isinstance(metadata, dict)
        or not all(isinstance(k, str) and isinstance(v, str) for k, v in metadata.items())
    ):
        findings.append(Finding(where, "metadata must map strings to strings"))
    for key in ("license", "allowed-tools"):
        if key in front and not isinstance(front[key], str):
            findings.append(Finding(where, f"{key} must be a string"))
    lines = (skill_dir / "SKILL.md").read_text(encoding="utf-8").count("\n")
    if lines > SKILL_MAX_LINES:
        findings.append(Finding(where, f"{lines} lines; keep SKILL.md under {SKILL_MAX_LINES}"))
    tokens = estimate_tokens(body)
    if tokens > SKILL_MAX_BODY_TOKENS:
        findings.append(Finding(where, f"about {tokens} tokens of instructions; keep under {SKILL_MAX_BODY_TOKENS}"))
    for target in re.findall(r"\]\(([^)\s]+)\)", body):
        if re.match(r"^[a-z]+:", target) or target.startswith("#"):
            continue
        resolved = skill_dir / target.split("#", 1)[0]
        if not _within(skill_dir, resolved) or not resolved.exists():
            findings.append(Finding(where, f"link {target!r} does not resolve inside the skill"))
    return findings


def estimate_tokens(text: str) -> int:
    """A conservative token estimate (about four characters per token)."""
    return (len(text) + 3) // 4


def discover_skills(root: Path) -> tuple[list[Path], list[Finding]]:
    """Spec 7.1: each immediate child of skills/ with a regular SKILL.md is a skill."""
    skills_path = root / "skills"
    if not skills_path.exists() and not skills_path.is_symlink():
        return [], []
    if not _within(root, skills_path) or not skills_path.is_dir():
        return [], [Finding("skills", "must resolve to a directory inside the plugin root")]
    skills, findings = [], []
    for child in sorted(skills_path.iterdir()):
        marker = child / "SKILL.md"
        if child.is_dir() and marker.is_file():
            if not _within(root, marker):
                findings.append(Finding(_rel(root, marker), "resolves outside the plugin root"))
                continue
            skills.append(child)
        else:
            findings.append(Finding(_rel(root, child), "is not a skill directory with a SKILL.md", "warning"))
    for nested in skills_path.glob("*/**/SKILL.md"):
        if nested.parent.parent != skills_path:
            findings.append(Finding(_rel(root, nested), "nested SKILL.md is never discovered by clients"))
    return skills, findings


def check_containment(root: Path) -> list[Finding]:
    """Spec 4.1: every package path resolves inside the plugin root."""
    findings = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink() and not _within(root, path):
            findings.append(Finding(_rel(root, path), "symlink resolves outside the plugin root"))
    return findings


def check_layout(root: Path, manifest: dict | None, repo_root: Path | None) -> list[Finding]:
    """Repository policy: a clean plugin root and a license identical to the repository's."""
    allowed = {"plugin.json", "mcp.json", "skills"} | PLUGIN_ROOT_EXTRAS
    if manifest and isinstance(manifest.get("extensions"), dict):
        allowed |= set(manifest["extensions"])
    findings = []
    for entry in sorted(root.iterdir()):
        if entry.name not in allowed:
            findings.append(Finding(entry.name, "unexpected entry in the plugin root"))
    if repo_root is not None and (repo_root / "LICENSE").is_file():
        license_path = root / "LICENSE"
        if not license_path.is_file() or license_path.read_bytes() != (repo_root / "LICENSE").read_bytes():
            findings.append(Finding("LICENSE", "must be an exact copy of the repository LICENSE"))
    return findings


def validate_plugin(root: Path, schemas_dir: Path, repo_root: Path | None = None) -> list[Finding]:
    root = root.resolve()
    schemas = load_schemas(schemas_dir)
    manifest, findings = check_manifest(root, schemas)
    if manifest is None:
        return findings
    findings += check_mcp(root, schemas, manifest)
    skills, discovered = discover_skills(root)
    findings += discovered
    for skill in skills:
        findings += check_skill(root, skill)
    findings += check_containment(root)
    findings += check_layout(root, manifest, repo_root)
    # Imported here: the OpenAI rules build on this module's helpers.
    from .openai_listing import check_extension

    findings += check_extension(manifest, root)
    return findings


# Claude Code reads its own plugin format, not Agent Plugins, so the
# repository root carries a Claude Code marketplace entry for the portable
# package. These are the transport names each format uses for the same thing.
CLAUDE_TRANSPORTS = {"streamable-http": "http", "sse": "sse", "stdio": "stdio"}
CLAUDE_SHARED_FIELDS = ("version", "description", "license", "homepage", "repository", "keywords")


def claude_servers(portable: dict) -> dict:
    """The portable package's servers as Claude Code's entry declares them.

    Claude Code names the transports differently, and Rhover's server by Claude's sign-in-first address.
    """
    servers = {}
    for name, server in portable.items():
        server = dict(server)
        server["type"] = CLAUDE_TRANSPORTS.get(server.get("type"), server.get("type"))
        if server.get("url") == PUBLIC_MCP_URL:
            server["url"] = CLAUDE_MCP_URL
        servers[name] = server
    return servers


def check_claude_marketplace(repo_root: Path, plugin_root: Path) -> list[Finding]:
    """Keep .claude-plugin/marketplace.json equivalent to the portable package."""
    path = repo_root / ".claude-plugin" / "marketplace.json"
    where = ".claude-plugin/marketplace.json"
    if not path.is_file():
        return []
    try:
        market = json.loads(path.read_text(encoding="utf-8"))
        manifest = json.loads((plugin_root / "plugin.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [Finding(where, f"cannot read: {exc}")]
    source = "./" + str(plugin_root.relative_to(repo_root.resolve()))
    entries = [e for e in market.get("plugins", []) if e.get("source") == source]
    if len(entries) != 1:
        return [Finding(where, f"needs exactly one plugin entry with source {source!r}")]
    entry = entries[0]
    findings = []
    if entry.get("name") != manifest.get("name"):
        findings.append(Finding(where, f"name {entry.get('name')!r} differs from plugin.json {manifest.get('name')!r}"))
    for key in CLAUDE_SHARED_FIELDS:
        if entry.get(key) != manifest.get(key):
            findings.append(Finding(where, f"{key} differs from plugin.json"))
    if entry.get("strict") is not False:
        findings.append(Finding(where, "strict must be false: the portable package has no Claude Code manifest"))
    skills, _ = discover_skills(plugin_root)
    expected = sorted(f"./skills/{s.name}" for s in skills)
    if sorted(entry.get("skills", [])) != expected:
        findings.append(Finding(where, f"skills must list exactly {expected}"))
    mcp_path = plugin_root / "mcp.json"
    portable = json.loads(mcp_path.read_text()).get("mcpServers", {}) if mcp_path.is_file() else {}
    translated = claude_servers(portable)
    if entry.get("mcpServers", {}) != translated:
        findings.append(Finding(where, f"mcpServers must equal mcp.json translated for Claude Code: {translated}"))
    return findings


def check_claude_install_links(repo_root: Path, files: list[Path] | None = None) -> list[Finding]:
    """Every link to Claude's Add custom connector dialog prefills Claude's address, with only Claude's parameters."""
    findings = []
    for path in files if files is not None else tracked_files(repo_root):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        where = _rel(repo_root, path)
        for link in sorted(set(CLAUDE_INSTALL_LINK.findall(text))):
            pairs = parse_qsl(urlsplit(link).query, keep_blank_values=True)
            query = dict(pairs)
            if sorted(name for name, _ in pairs) != sorted(CLAUDE_INSTALL_PARAMS):
                findings.append(
                    Finding(where, f"Claude install link must carry exactly {', '.join(CLAUDE_INSTALL_PARAMS)}: {link}")
                )
            elif query["modal"] != "add-custom-connector":
                findings.append(Finding(where, f"Claude install link must open modal=add-custom-connector: {link}"))
            elif query["connectorUrl"] != CLAUDE_MCP_URL:
                findings.append(Finding(where, f"Claude install link must prefill {CLAUDE_MCP_URL}: {link}"))
    return findings


def tracked_files(repo_root: Path) -> list[Path]:
    out = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        check=True,
        capture_output=True,
    ).stdout.decode()
    return [repo_root / p for p in out.split("\0") if p]


def check_public_hygiene(repo_root: Path, files: list[Path] | None = None) -> list[Finding]:
    """No credentials and no non-public Rhover hostnames in public files."""
    findings = []
    for path in files if files is not None else tracked_files(repo_root):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        where = _rel(repo_root, path)
        for pattern in SECRET_PATTERNS:
            if pattern.search(text):
                findings.append(Finding(where, f"looks like a credential ({pattern.pattern[:24]}...)"))
        # Percent-decoded first, so an address inside a link's query is read as the host it names.
        for host in {m.group(1).lower() for m in RHOVER_HOST.finditer(unquote(text))}:
            if host not in PUBLIC_RHOVER_HOSTS:
                findings.append(Finding(where, f"names non-public Rhover host {host!r}"))
    return findings


def check_upstream_schemas(schemas_dir: Path, timeout: float = 30) -> list[Finding]:
    """Compare the vendored schemas with the canonical published ones."""
    findings = []
    for name in SCHEMA_FILES:
        url = f"{SCHEMA_BASE}/{SPEC_VERSION}/{name}"
        with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 (fixed https URL)
            upstream = json.loads(response.read())
        vendored = json.loads((schemas_dir / SPEC_VERSION / name).read_text())
        if upstream != vendored:
            findings.append(Finding(f"schemas/agent-plugins/{SPEC_VERSION}/{name}", f"differs from {url}"))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate the Agent Plugin in this repository.")
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="repository root")
    parser.add_argument("--plugin", type=Path, help="plugin root (default: <repo>/plugin)")
    parser.add_argument("--schemas", type=Path, help="vendored schemas (default: <repo>/schemas/agent-plugins)")
    parser.add_argument("--no-hygiene", action="store_true", help="skip the public-repository scan")
    parser.add_argument("--check-upstream", action="store_true", help="compare vendored schemas with agent-plugins.org")
    args = parser.parse_args(argv)
    repo = args.repo.resolve()
    plugin = (args.plugin or repo / "plugin").resolve()
    schemas = (args.schemas or repo / "schemas" / "agent-plugins").resolve()

    from .openai_listing import check_agents_marketplace

    findings = validate_plugin(plugin, schemas, repo)
    findings += check_claude_marketplace(repo, plugin)
    findings += check_agents_marketplace(repo, plugin)
    if not args.no_hygiene:
        findings += check_public_hygiene(repo)
        findings += check_claude_install_links(repo)
    if args.check_upstream:
        findings += check_upstream_schemas(schemas)
    for finding in findings:
        print(finding)
    errors = [f for f in findings if f.level == "error"]
    skills, _ = discover_skills(plugin)
    print(
        f"{'FAIL' if errors else 'OK'}: {_rel(repo, plugin)} (Agent Plugins {SPEC_VERSION}), "
        f"{len(skills)} skill(s), {len(errors)} error(s), {len(findings) - len(errors)} warning(s)"
    )
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
