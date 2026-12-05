"""Build and check the OpenAI plugin directory submission ZIP. Offline only.

OpenAI configures a remote server's sign-in inside each ``mcp.json`` server
entry (``extensions["com.openai"].auth``), but Agent Plugins 1.0.0 server
entries are closed: an unknown field makes the entry invalid in every other
conformant client. So ``plugin/mcp.json`` stays canonical, and this module
builds a separate package for the OpenAI portal:

- the portable package from ``plugin/``, byte for byte, except
- ``mcp.json`` with the OpenAI-only server block (sign-in scopes and client
  registration from ``submission/openai.toml``), and
- ``plugin.json`` with ``review`` and ``publication`` under
  ``extensions["com.openai"]``, the review cases' prompts copied from the
  evaluation scenarios they name.

The ZIP is reproducible: sorted entries with fixed timestamps and modes, so
rebuilding the same commit gives the same archive. ``check_zip`` mirrors every
submission rule a file can show, from the archive limits to the review cases;
the rules that need OpenAI's portal or Rhover's live service (domain
verification, the tool scan, annotation justifications, reviewer credentials)
are listed by ``NOT_CHECKED`` instead. Nothing here uploads or connects.

Sources (read 2026-12-05): https://developers.openai.com/plugins/deploy/submission,
https://developers.openai.com/plugins/deploy/submission-errors,
https://developers.openai.com/plugins/build/plugins ("Configure MCP authentication").
"""

from __future__ import annotations

import json
import stat
import tempfile
import tomllib
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import openai_listing as listing
from .validate import (
    SECRET_PATTERNS,
    Finding,
    check_manifest,
    check_mcp,
    check_skill,
    discover_skills,
    load_schemas,
    parse_skill,
)

SETTINGS = Path("submission") / "openai.toml"
SCENARIOS = Path("evals") / "scenarios"
OUT_DIR = Path("dist") / "openai"
NAMESPACE = listing.NAMESPACE
# A fixed timestamp keeps the archive reproducible (the earliest a ZIP can hold).
ZIP_DATE = (1980, 1, 1, 0, 0, 0)
FILE_MODE = 0o100644
# Archive limits (submission-errors, "ZIP structure and limit errors").
ARCHIVE_MAX_BYTES = 100 * 1000 * 1000
ARCHIVE_MAX_ENTRIES = 5000
ARCHIVE_MAX_UNCOMPRESSED = 512 * 1024 * 1024
MEMBER_MAX_BYTES = 100 * 1024 * 1024
PATH_MAX_SEGMENTS = 20
# OpenAI states a path-length limit without publishing the number; this
# stand-in keeps every path far below any common filesystem limit.
PATH_MAX_LENGTH = 1024
SUPPORTED_COMPRESSION = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
POSITIVE_CASES = 5
NEGATIVE_CASES = 3
CASE_DESCRIPTION_MAX = 4000
AUTH_TYPES = ("none", "oauth", "mixed", "api_key")
CLIENT_MODES = ("provided", "dcr", "cimd")
# Registration methods this package may declare: no client ID or secret in the package.
PACKAGE_CLIENT_MODES = ("cimd", "dcr")
AUTH_URL_FIELDS = (
    "authorizationUrl",
    "tokenUrl",
    "registrationUrl",
    "authorizationServerBase",
    "resource",
    "oidcConfigurationUrl",
    "oidcUserinfoEndpoint",
)
AUTH_FIELDS = (
    {"type", "client", "baseScopes", "defaultScopes", "oidcEnabled", "oidcScopesSupported"} | set(AUTH_URL_FIELDS)
) | {"headerScheme", "headerName"}
FORBIDDEN_KEYS = ("clientSecret", "test_credentials", "reviewer_instructions")
FORBIDDEN_FILES = (".app.json", "hooks/hooks.json")
NOT_CHECKED = (
    "a verified developer identity and the policy attestations (OpenAI portal)",
    "domain verification at /.well-known/openai-apps-challenge on the MCP host",
    "a successful, current tool scan of the production MCP server",
    "explicit readOnlyHint, openWorldHint and destructiveHint values and their justifications on every tool",
    "reviewer credentials, entered in the portal (never in the package)",
    "the safety scans of every bundled skill",
    "that the listing URLs are reachable and name the same publisher",
)


@dataclass(frozen=True)
class Settings:
    scopes: list[str]
    client_registration: str
    countries: list[str]
    release_notes: str
    demo_recording_url: str
    positive: list[dict]
    negative: list[dict]


def load_settings(repo: Path) -> Settings:
    data = tomllib.loads((repo / SETTINGS).read_text(encoding="utf-8"))
    auth, publication, review = data.get("auth", {}), data.get("publication", {}), data.get("review", {})
    return Settings(
        scopes=list(auth.get("sign_in_scopes", [])),
        client_registration=auth.get("client_registration", ""),
        countries=list(publication.get("countries", [])),
        release_notes=publication.get("release_notes", ""),
        demo_recording_url=review.get("demo_recording_url", ""),
        positive=list(review.get("positive", [])),
        negative=list(review.get("negative", [])),
    )


def review_cases(repo: Path, settings: Settings) -> dict[str, list[dict]]:
    """The review cases, each prompt copied from the evaluation scenario it names."""
    prompts = scenario_prompts(repo)
    cases: dict[str, list[dict]] = {"positive": [], "negative": []}
    for kind, entries in (("positive", settings.positive), ("negative", settings.negative)):
        for entry in entries:
            scenario = entry.get("scenario")
            if scenario not in prompts:
                raise ValueError(f"{SETTINGS}: review.{kind} names unknown scenario {scenario!r}")
            case = {"description": entry.get("description", ""), "prompt": prompts[scenario]}
            for key in ("tools_triggered", "expected_behavior"):
                if key in entry:
                    case[key] = entry[key]
            cases[kind].append(case)
    return cases


def scenario_prompts(repo: Path) -> dict[str, str]:
    """Each evaluation scenario's prompt by id (the files evals/README.md describes)."""
    prompts = {}
    for path in sorted((repo / SCENARIOS).glob("*.toml")):
        for scenario in tomllib.loads(path.read_text(encoding="utf-8")).get("scenario", []):
            prompts[scenario["id"]] = scenario["prompt"].strip()
    return prompts


def submission_manifest(repo: Path, settings: Settings) -> dict:
    manifest = json.loads((repo / "plugin" / "plugin.json").read_text(encoding="utf-8"))
    extension = manifest.setdefault("extensions", {}).setdefault(NAMESPACE, {})
    review: dict = {"test_cases": review_cases(repo, settings)}
    if settings.demo_recording_url:
        review["demo_recording_url"] = settings.demo_recording_url
    extension["review"] = review
    extension["publication"] = {"countries": settings.countries, "release_notes": settings.release_notes}
    return manifest


def submission_mcp(repo: Path, settings: Settings) -> dict:
    """plugin/mcp.json plus the OpenAI-only sign-in block on its one remote server."""
    config = json.loads((repo / "plugin" / "mcp.json").read_text(encoding="utf-8"))
    servers = config.get("mcpServers", {})
    if len(servers) != 1:
        raise ValueError(f"plugin/mcp.json must declare exactly one server for submission, not {len(servers)}")
    server = next(iter(servers.values()))
    auth = {"type": "oauth", "client": {"mode": settings.client_registration}, "defaultScopes": settings.scopes}
    server["extensions"] = {NAMESPACE: {"auth": auth}}
    return config


def package_files(repo: Path, settings: Settings) -> dict[str, bytes]:
    """Every file of the submission package, keyed by its archive path.

    Hidden files (``.DS_Store`` and the like) are left out: the package has
    none of its own, and a hidden skill directory is invalid anyway.
    """
    root = repo / "plugin"
    files: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if path.is_file() and not any(part.startswith(".") for part in rel.parts):
            files[rel.as_posix()] = path.read_bytes()
    files["plugin.json"] = _json_bytes(submission_manifest(repo, settings))
    files["mcp.json"] = _json_bytes(submission_mcp(repo, settings))
    return dict(sorted(files.items()))


def _json_bytes(data: dict) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def zip_name(repo: Path) -> str:
    manifest = json.loads((repo / "plugin" / "plugin.json").read_text(encoding="utf-8"))
    return f"{manifest['name']}-{manifest['version']}.zip"


def build(repo: Path, out_dir: Path | None = None) -> Path:
    """Write the submission ZIP (default dist/openai/<name>-<version>.zip) and return its path."""
    settings = load_settings(repo)
    files = package_files(repo, settings)
    target = (out_dir or repo / OUT_DIR) / zip_name(repo)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".zip.partial")
    with zipfile.ZipFile(partial, "w") as archive:
        for name, data in files.items():
            info = zipfile.ZipInfo(name, date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = FILE_MODE << 16
            archive.writestr(info, data, compresslevel=9)
    partial.replace(target)
    return target


# --- checks -------------------------------------------------------------------------------------


def check_archive(archive: zipfile.ZipFile, size: int) -> list[Finding]:
    """Archive structure and limits, before anything is extracted."""
    where = "archive"
    findings = []
    infos = archive.infolist()
    if not infos:
        return [Finding(where, "is empty")]
    if size > ARCHIVE_MAX_BYTES:
        findings.append(Finding(where, f"{size} bytes compressed; the limit is 100 MB"))
    if len(infos) > ARCHIVE_MAX_ENTRIES:
        findings.append(Finding(where, f"{len(infos)} entries; the limit is {ARCHIVE_MAX_ENTRIES}"))
    if sum(i.file_size for i in infos) > ARCHIVE_MAX_UNCOMPRESSED:
        findings.append(Finding(where, "extracts to more than 512 MiB"))
    exact: set[str] = set()
    folded: dict[str, str] = {}
    files: set[str] = set()
    dirs: set[str] = set()
    for info in infos:
        name = info.filename
        problem = _member_path_problem(name)
        if problem:
            findings.append(Finding(where, f"entry {name!r} {problem}"))
            continue
        mode = info.external_attr >> 16
        if info.create_system == 3 and mode and not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
            findings.append(Finding(where, f"entry {name!r} is not a regular file or directory"))
        if info.flag_bits & 0x1 or info.compress_type not in SUPPORTED_COMPRESSION:
            findings.append(Finding(where, f"entry {name!r} is encrypted or uses unsupported compression"))
        if info.file_size > MEMBER_MAX_BYTES:
            findings.append(Finding(where, f"entry {name!r} is larger than 100 MiB"))
        clean = name.rstrip("/")
        key = unicodedata.normalize("NFC", clean).casefold()
        if clean in exact:
            findings.append(Finding(where, f"entry {name!r} appears twice"))
        elif key in folded:
            findings.append(Finding(where, f"entry {name!r} collides with {folded[key]!r} after normalization"))
        exact.add(clean)
        folded.setdefault(key, clean)
        (dirs if info.is_dir() else files).add(clean)
        dirs.update(str(parent) for parent in PurePosixPath(clean).parents if str(parent) != ".")
    for conflict in sorted(files & dirs):
        findings.append(Finding(where, f"{conflict!r} is both a file and a directory"))
    return findings


def _member_path_problem(name: str) -> str | None:
    clean = name[:-1] if name.endswith("/") else name
    if not clean:
        return "has an empty path"
    if clean != clean.strip():
        return "begins or ends with whitespace"
    if "\\" in clean:
        return "uses a backslash"
    if clean.startswith("/") or (len(clean) > 1 and clean[1] == ":"):
        return "is absolute"
    segments = clean.split("/")
    if any(s == "" for s in segments):
        return "has an empty segment"
    if any(s in (".", "..") for s in segments):
        return "has a '.' or '..' segment"
    if len(segments) > PATH_MAX_SEGMENTS:
        return f"has more than {PATH_MAX_SEGMENTS} segments"
    if len(clean) > PATH_MAX_LENGTH:
        return f"is longer than {PATH_MAX_LENGTH} characters"
    return None


def plugin_root_of(names: list[str], tmp: Path) -> tuple[Path | None, list[Finding]]:
    """One plugin root: the archive root, or a single top-level directory with no siblings."""
    where = "archive"
    if "plugin.json" in names:
        return tmp, []
    tops = {n.split("/", 1)[0] for n in names}
    if len(tops) == 1 and f"{next(iter(tops))}/plugin.json" in names:
        return tmp / next(iter(tops)), []
    nested = [n for n in names if n.endswith("/plugin.json")]
    if len(tops) == 1 or not nested:
        return None, [Finding(where, "has no plugin.json at its root or in one top-level directory")]
    return None, [Finding(where, "must hold exactly one plugin root with no sibling files")]


def check_zip(zip_path: Path, schemas_dir: Path) -> list[Finding]:
    """Every submission rule the archive itself can show."""
    if not zipfile.is_zipfile(zip_path):
        return [Finding(zip_path.name, "is not a valid ZIP file")]
    with zipfile.ZipFile(zip_path) as archive:
        findings = check_archive(archive, zip_path.stat().st_size)
        if any(f.level == "error" for f in findings):
            return findings
        names = [i.filename for i in archive.infolist() if not i.is_dir()]
        with tempfile.TemporaryDirectory(prefix="rhover-openai-") as scratch:
            tmp = Path(scratch)
            for info in archive.infolist():
                target = tmp / info.filename
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(info))
            root, problems = plugin_root_of(names, tmp)
            if root is None:
                return findings + problems
            findings += check_package(root, schemas_dir)
    return findings


def check_package(root: Path, schemas_dir: Path) -> list[Finding]:
    """The extracted package: manifest, listing, skills, MCP block, review and publication."""
    schemas = load_schemas(schemas_dir)
    manifest, findings = check_manifest(root, schemas)
    if manifest is None:
        return findings
    findings += listing.check_extension(manifest, root)
    extension = (manifest.get("extensions") or {}).get(NAMESPACE)
    if not isinstance(extension, dict):
        return findings + [Finding("plugin.json", f'extensions["{NAMESPACE}"] is required for submission')]
    findings += check_skills(root, manifest)
    servers, mcp_findings = check_submission_mcp(root, schemas, manifest)
    findings += mcp_findings
    findings += check_review(extension.get("review"), servers)
    findings += check_publication(extension.get("publication"))
    for rel in FORBIDDEN_FILES:
        if (root / rel).exists():
            findings.append(Finding(rel, "public submission rejects registered-app references and lifecycle hooks"))
    for name in ("plugin.json", "mcp.json"):
        path = root / name
        if path.is_file():
            for key in _keys(json.loads(path.read_text(encoding="utf-8"))):
                if key in FORBIDDEN_KEYS:
                    findings.append(Finding(name, f"must not contain {key!r}; enter it in the portal instead"))
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if any(pattern.search(text) for pattern in SECRET_PATTERNS):
            findings.append(Finding(path.relative_to(root).as_posix(), "looks like it contains a credential"))
    return findings


def _keys(value: object) -> list[str]:
    if isinstance(value, dict):
        return [k for k, v in value.items() for k in (k, *_keys(v))]
    if isinstance(value, list):
        return [k for v in value for k in _keys(v)]
    return []


def check_skills(root: Path, manifest: dict) -> list[Finding]:
    """Skill rules of the portal on top of the Agent Skills ones."""
    skills, findings = discover_skills(root)
    findings = [f for f in findings if f.level == "error"]
    if not skills:
        findings.append(Finding("skills", "a submission needs at least one valid skill"))
    names: set[str] = set()
    for skill in skills:
        findings += check_skill(root, skill)
        where = f"skills/{skill.name}/SKILL.md"
        if skill.name.startswith("."):
            findings.append(Finding(where, "skill directories must not begin with '.'"))
        front, body, _ = parse_skill(skill / "SKILL.md")
        if not body.strip():
            findings.append(Finding(where, "has no instructions"))
        name = (front or {}).get("name")
        if isinstance(name, str):
            if len(f"{manifest.get('name')}:{name}") > 64:
                findings.append(Finding(where, "plugin-name:skill-name must be 64 characters or fewer"))
            if name in names:
                findings.append(Finding(where, f"skill name {name!r} repeats"))
            names.add(name)
    return findings


def check_submission_mcp(root: Path, schemas: dict, manifest: dict) -> tuple[dict, list[Finding]]:
    """One remote HTTPS server, no headers, and a valid OpenAI sign-in block.

    With the OpenAI block removed, the configuration must still be a valid
    Agent Plugins ``mcp.json``: the package adds only that block.
    """
    where = "mcp.json"
    path = root / where
    if not path.is_file():
        return {}, [Finding(where, "a plugin with an MCP server must include mcp.json")]
    config = json.loads(path.read_text(encoding="utf-8"))
    servers = config.get("mcpServers") if isinstance(config, dict) else None
    if not isinstance(servers, dict):
        return {}, [Finding(where, "mcpServers must be an object")]
    findings = []
    portable = json.loads(json.dumps(config))
    for name, server in portable["mcpServers"].items():
        if not name.strip():
            findings.append(Finding(where, "every server needs a non-empty name"))
        if isinstance(server, dict):
            server.pop("extensions", None)
    with tempfile.TemporaryDirectory(prefix="rhover-openai-mcp-") as scratch:
        (Path(scratch) / where).write_text(json.dumps(portable))
        findings += check_mcp(Path(scratch), schemas, manifest)
    if len(servers) != 1:
        findings.append(Finding(where, f"declares {len(servers)} servers; plugin-level review cases need exactly one"))
    for name, server in servers.items():
        at = f"{where}: mcpServers.{name}"
        if not isinstance(server, dict):
            findings.append(Finding(at, "must be an object"))
            continue
        if server.get("type") != "streamable-http" or not str(server.get("url", "")).startswith("https://"):
            findings.append(Finding(at, "submission needs a remote streamable-http server on HTTPS"))
        if server.get("headers"):
            findings.append(Finding(at, "public submission rejects non-empty server headers"))
        auth = ((server.get("extensions") or {}).get(NAMESPACE) or {}).get("auth")
        findings += check_auth(auth, at)
    return servers, findings


def check_auth(auth: object, where: str) -> list[Finding]:
    field = f'extensions["{NAMESPACE}"].auth'
    if not isinstance(auth, dict):
        return [Finding(where, f"{field} is required: Rhover signs people in with OAuth")]
    findings = []
    for key in sorted(set(auth) - AUTH_FIELDS):
        findings.append(Finding(where, f"{field}.{key} is not a field OpenAI documents"))
    kind = auth.get("type")
    if kind not in AUTH_TYPES:
        findings.append(Finding(where, f"{field}.type must be one of {', '.join(AUTH_TYPES)}"))
    elif kind != "oauth":
        findings.append(Finding(where, f"{field}.type must be oauth: Rhover's tools need the person signed in"))
    client = auth.get("client")
    if client is not None:
        mode = client.get("mode") if isinstance(client, dict) else None
        if mode not in CLIENT_MODES:
            findings.append(Finding(where, f"{field}.client.mode must be one of {', '.join(CLIENT_MODES)}"))
        elif mode not in PACKAGE_CLIENT_MODES:
            findings.append(Finding(where, f"{field}.client.mode must be cimd or dcr: no client ID in the package"))
        elif set(client) - {"mode"}:
            findings.append(Finding(where, f"{field}.client must hold only mode for {mode}"))
    for key in ("baseScopes", "defaultScopes", "oidcScopesSupported"):
        if key in auth:
            scopes = auth[key]
            if not isinstance(scopes, list) or not all(isinstance(s, str) and s.strip() for s in scopes):
                findings.append(Finding(where, f"{field}.{key} must be a list of non-empty scope strings"))
            elif len(set(scopes)) != len(scopes):
                findings.append(Finding(where, f"{field}.{key} repeats a scope"))
    if not auth.get("defaultScopes"):
        findings.append(Finding(where, f"{field}.defaultScopes must name the sign-in scopes"))
    for key in AUTH_URL_FIELDS:
        if key in auth:
            findings += listing.check_https_url(auth[key], where, f"{field}.{key}", listing.PACKAGE_URL_MAX)
    return findings


def check_review(review: object, servers: dict) -> list[Finding]:
    where = "plugin.json"
    field = f'extensions["{NAMESPACE}"].review'
    if not isinstance(review, dict):
        return [Finding(where, f"{field} with the review cases is required for an MCP submission")]
    findings = []
    cases = review.get("test_cases")
    if not isinstance(cases, dict):
        return [Finding(where, f"{field}.test_cases is required")]
    for kind, count in (("positive", POSITIVE_CASES), ("negative", NEGATIVE_CASES)):
        entries = cases.get(kind)
        if not isinstance(entries, list) or len(entries) != count:
            have = len(entries) if isinstance(entries, list) else 0
            findings.append(Finding(where, f"{field}.test_cases.{kind} needs exactly {count} cases, has {have}"))
            continue
        required = ("description", "prompt") + (("tools_triggered", "expected_behavior") if kind == "positive" else ())
        prompts: set[str] = set()
        for i, case in enumerate(entries):
            at = f"{field}.test_cases.{kind}[{i}]"
            if not isinstance(case, dict):
                findings.append(Finding(where, f"{at} must be an object"))
                continue
            for key in required:
                findings += listing.check_text(case.get(key), where, f"{at}.{key}", CASE_DESCRIPTION_MAX, True)
            prompt = case.get("prompt")
            if isinstance(prompt, str):
                if prompt in prompts:
                    findings.append(Finding(where, f"{at}.prompt repeats another case"))
                prompts.add(prompt)
            for key in ("file_attachment_urls",):
                for url in case.get(key, []):
                    findings += listing.check_https_url(url, where, f"{at}.{key}", listing.PACKAGE_URL_MAX)
            if "expected_output_url" in case:
                findings += listing.check_https_url(
                    case["expected_output_url"], where, f"{at}.expected_output_url", listing.PACKAGE_URL_MAX
                )
    if len(servers) != 1:
        findings.append(Finding(where, f"{field}.test_cases at plugin level needs exactly one MCP server"))
    url = review.get("demo_recording_url")
    if not url:
        findings.append(
            Finding(where, f"{field}.demo_recording_url is empty: record the walkthrough before submitting", "warning")
        )
    else:
        findings += listing.check_https_url(url, where, f"{field}.demo_recording_url", listing.PACKAGE_URL_MAX)
    for key in ("commerce", "commerce_description"):
        if key in review and not isinstance(review[key], bool if key == "commerce" else str):
            findings.append(Finding(where, f"{field}.{key} has the wrong type"))
    return findings


def check_publication(publication: object) -> list[Finding]:
    where = "plugin.json"
    field = f'extensions["{NAMESPACE}"].publication'
    if not isinstance(publication, dict):
        return [Finding(where, f"{field} with release_notes is required")]
    findings = listing.check_text(publication.get("release_notes"), where, f"{field}.release_notes", 4000, True)
    countries = publication.get("countries")
    if countries is not None and (
        not isinstance(countries, list)
        or not all(isinstance(c, str) and len(c) == 2 and c.isascii() and c.isupper() for c in countries)
    ):
        findings.append(Finding(where, f"{field}.countries must be uppercase two-letter country codes"))
    for key in ("commerce", "commerce_description"):
        if key in publication:
            findings.append(Finding(where, f"{field}.{key} belongs in review, not publication"))
    translations = publication.get("translations") or {}
    if not isinstance(translations, dict):
        findings.append(Finding(where, f"{field}.translations must be an object"))
        translations = {}
    for locale, text in translations.items():
        at = f"{field}.translations.{locale}"
        if not locale.strip() or not isinstance(text, dict):
            findings.append(Finding(where, f"{at} must be an object under a non-empty locale"))
            continue
        if text.get("subtitle") is not None:
            findings += listing.check_text(text["subtitle"], where, f"{at}.subtitle", listing.SHORT_DESCRIPTION_MAX)
        if text.get("description") is not None:
            findings += listing.check_text(text["description"], where, f"{at}.description", 4000, True)
    return findings


def build_and_check(repo: Path, out_dir: Path) -> tuple[Path, list[Finding]]:
    path = build(repo, out_dir)
    return path, check_zip(path, repo / "schemas" / "agent-plugins")
