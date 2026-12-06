"""OpenAI listing rules for the plugin's ``extensions["com.openai"]`` data.

Agent Plugins section 8 lets a client keep its own manifest data under a
reverse-domain namespace in ``plugin.json`` and its own files in a top-level
directory of the same name. OpenAI reads listing, onboarding, review and
publication settings from ``extensions["com.openai"]``; this repository keeps
the listing icons in ``plugin/com.openai/``. ``rc-validate`` applies these
rules to ``plugin/`` and ``rc-release --target openai`` to the submission ZIP,
so the listing is held to the public-directory limits before anyone uploads it.

This module also checks the repository marketplace that ChatGPT desktop and
Codex read, ``.agents/plugins/marketplace.json``.

Sources (read 2026-12-05; the hashes are in the extensions plan report):
- https://developers.openai.com/plugins/deploy/submission ("Manifest fields", "Icons")
- https://developers.openai.com/plugins/deploy/submission-errors (every rule named below)
- https://developers.openai.com/plugins/build/plugins ("Marketplace metadata", "Path rules")
- openai/codex ``codex-rs/core-plugins/src/marketplace.rs`` (marketplace policy values)
"""

from __future__ import annotations

import json
import math
import re
import struct
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

from .validate import Finding, discover_skills

NAMESPACE = "com.openai"
CATEGORIES = (
    "Productivity",
    "Creativity",
    "Developer Tools",
    "Business & Operations",
    "Data & Analytics",
    "Communication",
    "Education & Research",
    "Security",
    "Finance",
    "Healthcare",
    "Travel",
    "Entertainment",
    "Other",
)
# Final directory submission limits (submission-errors, "Final directory submission").
DISPLAY_NAME_MAX = 30
SHORT_DESCRIPTION_MAX = 30
LONG_DESCRIPTION_MAX = 4000
DEVELOPER_NAME_MAX = 80
CAPABILITIES_MAX = 20
CAPABILITY_MAX = 120
PROMPTS_MAX = 3
PROMPT_MAX = 128
LISTING_URL_MAX = 1024
PACKAGE_URL_MAX = 2048
NAME_MAX = 64
VERSION_MAX = 64
DESCRIPTION_MAX = 1024
AUTHOR_NAME_MAX = 120
AUTHOR_EMAIL_MAX = 320
KEYWORDS_MAX = 25
LISTING_URLS = ("websiteURL", "supportURL", "privacyPolicyURL", "termsOfServiceURL")
# Images (submission "Icons" and submission-errors "Image errors").
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".svg")
IMAGE_MAX_BYTES = 5 * 1024 * 1024
IMAGE_MIN_PX = 48
RASTER_MAX_PX = 4096
REQUIRED_ICONS = ("logo", "composerIcon")
OPTIONAL_ICONS = ("logoDark", "composerIconDark")
HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
PACKAGE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
MENTION = re.compile(r"(?<![\w.])@[A-Za-z0-9]")
# Settings public submission rejects: registered-app references and lifecycle hooks.
FORBIDDEN_EXTENSION_KEYS = ("apps", "hooks")
# Marketplace policy values (openai/codex marketplace.rs, MarketplacePluginPolicy).
INSTALLATION_POLICIES = ("AVAILABLE", "INSTALLED_BY_DEFAULT", "NOT_AVAILABLE")
AUTHENTICATION_POLICIES = ("ON_INSTALL", "ON_USE")
AGENTS_MARKETPLACE = Path(".agents") / "plugins" / "marketplace.json"


def unsupported_text(value: str, multiline: bool = False) -> str | None:
    """Return why ``value`` is not supported text, or None.

    Supported text excludes control characters, Unicode line and paragraph
    separators and invisible formatting characters; only multi-line fields
    may contain line breaks.
    """
    if not value.strip():
        return "is empty or only whitespace"
    for ch in value:
        if ch == "\n" and multiline:
            continue
        if ch in "\n\r":
            return "must fit on one line"
        if ch in "  " or unicodedata.category(ch) in ("Cc", "Cf", "Co", "Cs", "Cn"):
            return f"contains unsupported character U+{ord(ch):04X}"
    return None


def check_text(value: object, where: str, field: str, limit: int, multiline: bool = False) -> list[Finding]:
    if not isinstance(value, str):
        return [Finding(where, f"{field} is required and must be a string")]
    problem = unsupported_text(value, multiline)
    if problem:
        return [Finding(where, f"{field} {problem}")]
    if len(value) > limit:
        return [Finding(where, f"{field} is {len(value)} characters; the limit is {limit}")]
    return []


def check_https_url(value: object, where: str, field: str, limit: int) -> list[Finding]:
    if not isinstance(value, str) or not value:
        return [Finding(where, f"{field} is required and must be a non-empty string")]
    if len(value) > limit:
        return [Finding(where, f"{field} is {len(value)} characters; the limit is {limit}")]
    if any(ch.isspace() or unicodedata.category(ch) in ("Cc", "Cf") for ch in value):
        return [Finding(where, f"{field} contains unsupported characters")]
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname:
        return [Finding(where, f"{field} must be an HTTPS URL with a host: {value!r}")]
    if parts.username is not None or parts.password is not None:
        return [Finding(where, f"{field} must not contain credentials")]
    return []


def relative_luminance(color: str) -> float:
    def channel(c: int) -> float:
        s = c / 255
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(a: str, b: str) -> float:
    """WCAG 2 contrast ratio of two #RRGGBB colors."""
    la, lb = sorted((relative_luminance(a), relative_luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def check_identity(manifest: dict, where: str = "plugin.json") -> list[Finding]:
    """Package identity rules a directory submission applies to the root fields."""
    findings = []
    name = manifest.get("name")
    if not isinstance(name, str) or not PACKAGE_NAME.match(name) or len(name) > NAME_MAX:
        findings.append(Finding(where, f"name must be 1-{NAME_MAX} ASCII letters, digits, '_' or '-': {name!r}"))
    version = manifest.get("version")
    if not isinstance(version, str) or not version or len(version) > VERSION_MAX:
        findings.append(Finding(where, f"version is required for submission, at most {VERSION_MAX} characters"))
    findings += check_text(manifest.get("description"), where, "description", DESCRIPTION_MAX, multiline=True)
    author = manifest.get("author")
    if not isinstance(author, dict):
        findings.append(Finding(where, "author.name is required for submission"))
    else:
        findings += check_text(author.get("name"), where, "author.name", AUTHOR_NAME_MAX)
        if "email" in author:
            findings += check_text(author["email"], where, "author.email", AUTHOR_EMAIL_MAX)
        if "url" in author:
            findings += check_https_url(author["url"], where, "author.url", PACKAGE_URL_MAX)
    if "homepage" in manifest:
        findings += check_https_url(manifest["homepage"], where, "homepage", PACKAGE_URL_MAX)
    keywords = manifest.get("keywords", [])
    if isinstance(keywords, list) and len(keywords) > KEYWORDS_MAX:
        findings.append(Finding(where, f"{len(keywords)} keywords; submission allows at most {KEYWORDS_MAX}"))
    return findings


def check_interface(interface: object, root: Path, where: str = "plugin.json") -> list[Finding]:
    """Listing fields at the public-directory limits, with their images."""
    field = f'extensions["{NAMESPACE}"].interface'
    if not isinstance(interface, dict):
        return [Finding(where, f"{field} is required and must be an object")]
    findings = []
    findings += check_text(interface.get("displayName"), where, "interface.displayName", DISPLAY_NAME_MAX)
    findings += check_text(
        interface.get("shortDescription"), where, "interface.shortDescription", SHORT_DESCRIPTION_MAX
    )
    findings += check_text(
        interface.get("longDescription"), where, "interface.longDescription", LONG_DESCRIPTION_MAX, multiline=True
    )
    findings += check_text(interface.get("developerName"), where, "interface.developerName", DEVELOPER_NAME_MAX)
    category = interface.get("category")
    if category not in CATEGORIES:
        findings.append(Finding(where, f"interface.category must be one of {', '.join(CATEGORIES)}; got {category!r}"))
    capabilities = interface.get("capabilities", [])
    if not isinstance(capabilities, list) or not all(isinstance(c, str) for c in capabilities):
        findings.append(Finding(where, "interface.capabilities must be a list of strings"))
    else:
        if len(capabilities) > CAPABILITIES_MAX:
            findings.append(
                Finding(where, f"interface.capabilities has {len(capabilities)}; at most {CAPABILITIES_MAX}")
            )
        for i, capability in enumerate(capabilities):
            findings += check_text(capability, where, f"interface.capabilities[{i}]", CAPABILITY_MAX)
    for key in LISTING_URLS:
        findings += check_https_url(interface.get(key), where, f"interface.{key}", LISTING_URL_MAX)
    findings += check_prompts(interface.get("defaultPrompt"), where)
    for key, background in (("brandColor", "#FFFFFF"), ("brandColorDark", "#212121")):
        if key not in interface:
            continue
        color = interface[key]
        if not isinstance(color, str) or not HEX_COLOR.match(color):
            findings.append(Finding(where, f"interface.{key} must be a six-digit hex color such as #1ABCFE"))
        elif contrast(color, background) < 2:
            findings.append(
                Finding(where, f"interface.{key} {color} has {contrast(color, background):.2f}:1 against {background}")
            )
    for key in REQUIRED_ICONS + OPTIONAL_ICONS:
        if key not in interface:
            if key in REQUIRED_ICONS:
                findings.append(Finding(where, f"interface.{key} is required and must reference a square image"))
            continue
        findings += check_asset(root, interface[key], where, f"interface.{key}")
    return findings


def check_prompts(prompts: object, where: str) -> list[Finding]:
    if prompts is None:
        return []
    if isinstance(prompts, str):
        prompts = [prompts]
    if not isinstance(prompts, list) or not all(isinstance(p, str) for p in prompts):
        return [Finding(where, "interface.defaultPrompt must be a string or a list of strings")]
    findings = []
    if len(prompts) > PROMPTS_MAX:
        findings.append(Finding(where, f"interface.defaultPrompt has {len(prompts)} prompts; at most {PROMPTS_MAX}"))
    seen: set[str] = set()
    for i, prompt in enumerate(prompts):
        findings += check_text(prompt, where, f"interface.defaultPrompt[{i}]", PROMPT_MAX)
        if MENTION.search(prompt):
            findings.append(Finding(where, f"interface.defaultPrompt[{i}] must not contain an @mention"))
        key = " ".join(unicodedata.normalize("NFKC", prompt).split())
        if key in seen:
            findings.append(Finding(where, f"interface.defaultPrompt[{i}] repeats an earlier prompt"))
        seen.add(key)
    return findings


def resolve_asset(root: Path, value: object) -> tuple[Path | None, str | None]:
    """Resolve a ./-prefixed plugin-relative asset path, or say why it is unsafe."""
    if not isinstance(value, str) or not value:
        return None, "must be a non-empty file path string"
    if value != value.strip():
        return None, "must not begin or end with whitespace"
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        return None, "must not contain control characters"
    if not value.startswith("./"):
        return None, "must start with ./"
    rel = value[2:]
    if not rel or "\\" in rel or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
        return None, "must be a relative path inside the plugin"
    if any(part in ("", ".", "..") for part in rel.split("/")):
        return None, "must not contain empty, '.' or '..' segments"
    path = root / rel
    if not path.resolve().is_relative_to(root.resolve()):
        return None, "must reference a file inside the plugin"
    if not path.exists():
        return None, f"references a missing file {value!r}"
    if not path.is_file():
        return None, "must reference a regular file"
    return path, None


def check_asset(root: Path, value: object, where: str, field: str) -> list[Finding]:
    path, problem = resolve_asset(root, value)
    if problem:
        return [Finding(where, f"{field} {problem}")]
    assert path is not None
    return [Finding(where, f"{field}: {p}") for p in check_image(path)]


def check_image(path: Path) -> list[str]:
    """Directory branding image rules: type, size, square, at least 48 (raster at most 4096)."""
    suffix = path.suffix.lower()
    if suffix not in IMAGE_SUFFIXES:
        return [f"{path.name}: must end in {', '.join(IMAGE_SUFFIXES)}"]
    data = path.read_bytes()
    if len(data) > IMAGE_MAX_BYTES:
        return [f"{path.name}: {len(data)} bytes; images may be at most 5 MiB"]
    if suffix == ".svg":
        return [f"{path.name}: {p}" for p in svg_problems(data)]
    detected, size = raster_size(data)
    expected = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp"}[suffix]
    if detected is None or size is None:
        return [f"{path.name}: not a decodable PNG, JPEG or WebP image"]
    if detected != expected:
        return [f"{path.name}: the extension does not match the {detected.upper()} content"]
    width, height = size
    if width != height:
        return [f"{path.name}: {width}x{height} is not square"]
    if width < IMAGE_MIN_PX:
        return [f"{path.name}: {width}x{height} is smaller than {IMAGE_MIN_PX}x{IMAGE_MIN_PX}"]
    if width > RASTER_MAX_PX:
        return [f"{path.name}: {width}x{height} is larger than {RASTER_MAX_PX}x{RASTER_MAX_PX}"]
    return []


def svg_problems(data: bytes) -> list[str]:
    """SVG rules: UTF-8 XML, an <svg> root, numeric square dimensions of at least 48."""
    try:
        root = ET.fromstring(data.decode("utf-8"))
    except (UnicodeDecodeError, ET.ParseError) as exc:
        return [f"is not valid UTF-8 XML: {exc}"]
    if root.tag not in ("svg", "{http://www.w3.org/2000/svg}svg"):
        return ["the root element must be <svg>"]
    sizes = []
    view_box = root.get("viewBox")
    if view_box is not None:
        parts = view_box.replace(",", " ").split()
        try:
            numbers = [float(p) for p in parts]
        except ValueError:
            return [f"viewBox {view_box!r} is not numeric"]
        if len(numbers) != 4:
            return [f"viewBox {view_box!r} must have four numbers"]
        sizes.append(("viewBox", numbers[2], numbers[3]))
    width, height = root.get("width"), root.get("height")
    if width is not None or height is not None:
        try:
            sizes.append(("width and height", float(width or ""), float(height or "")))
        except ValueError:
            return [f"width {width!r} and height {height!r} must be numbers without units or percentages"]
    if not sizes:
        return ["must define a numeric viewBox or numeric width and height"]
    problems = []
    for label, w, h in sizes:
        if not (math.isfinite(w) and math.isfinite(h) and w > 0 and h > 0):
            problems.append(f"{label} must be positive finite numbers")
        elif w != h:
            problems.append(f"{label} {w:g}x{h:g} is not square")
        elif w < IMAGE_MIN_PX:
            problems.append(f"{label} {w:g}x{h:g} is smaller than {IMAGE_MIN_PX}x{IMAGE_MIN_PX}")
    return problems


def raster_size(data: bytes) -> tuple[str | None, tuple[int, int] | None]:
    """Detect PNG, JPEG or WebP and read its pixel size from the header."""
    if data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR":
        return "png", struct.unpack(">II", data[16:24])
    if data.startswith(b"\xff\xd8"):
        return "jpeg", _jpeg_size(data)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", _webp_size(data)
    return None, None


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        length = struct.unpack(">H", data[i + 2 : i + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            height, width = struct.unpack(">HH", data[i + 5 : i + 9])
            return width, height
        i += 2 + length
    return None


def _webp_size(data: bytes) -> tuple[int, int] | None:
    chunk = data[12:16]
    if chunk == b"VP8 " and len(data) >= 30:
        w, h = struct.unpack("<HH", data[26:30])
        return w & 0x3FFF, h & 0x3FFF
    if chunk == b"VP8L" and len(data) >= 25:
        bits = int.from_bytes(data[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8X" and len(data) >= 30:
        return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
    return None


def check_extension(manifest: dict, root: Path, where: str = "plugin.json") -> list[Finding]:
    """Everything OpenAI reads from ``extensions["com.openai"]``, plus identity rules.

    Applies only when the manifest declares the namespace: other clients
    ignore it (Agent Plugins 8.1), and a package without it has no OpenAI
    listing to hold to the directory limits.
    """
    extension = openai_extension(manifest)
    if extension is None:
        return []
    findings = check_identity(manifest, where)
    if not isinstance(extension, dict):
        return findings + [Finding(where, f'extensions["{NAMESPACE}"] must be an object')]
    findings += check_interface(extension.get("interface"), root, where)
    for key in FORBIDDEN_EXTENSION_KEYS:
        if key in extension:
            findings.append(Finding(where, f'extensions["{NAMESPACE}"].{key} cannot be submitted to the directory'))
    if "onboardingSkill" in extension:
        findings += check_onboarding_skill(extension["onboardingSkill"], root, where)
    return findings


def openai_extension(data: dict) -> object:
    """The ``extensions["com.openai"]`` value of a manifest or server entry; None when it has none."""
    extensions = data.get("extensions")
    return extensions.get(NAMESPACE) if isinstance(extensions, dict) else None


def check_onboarding_skill(value: object, root: Path, where: str) -> list[Finding]:
    field = f'extensions["{NAMESPACE}"].onboardingSkill'
    path, problem = resolve_asset(root, value)
    if problem:
        return [Finding(where, f"{field} {problem}")]
    assert path is not None
    skills, _ = discover_skills(root)
    if path.name != "SKILL.md" or path.parent.resolve() not in {s.resolve() for s in skills}:
        return [Finding(where, f"{field} must name the SKILL.md of a skill in skills/")]
    return []


def check_agents_marketplace(repo_root: Path, plugin_root: Path) -> list[Finding]:
    """The repository marketplace ChatGPT desktop and Codex read.

    Codex resolves ``source.path`` against the marketplace root (the
    repository root), not against ``.agents/plugins/``. The entry must point
    at the portable package and agree with its manifest.
    """
    path = repo_root / AGENTS_MARKETPLACE
    where = str(AGENTS_MARKETPLACE)
    if not path.is_file():
        return []
    try:
        market = json.loads(path.read_text(encoding="utf-8"))
        manifest = json.loads((plugin_root / "plugin.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [Finding(where, f"cannot read: {exc}")]
    if not isinstance(market, dict):
        return [Finding(where, "must contain a JSON object")]
    if not isinstance(manifest, dict):
        return [Finding("plugin.json", "must contain a JSON object")]
    findings = []
    name = market.get("name")
    if not isinstance(name, str) or not re.match(r"^[a-z0-9]+(?:-[a-z0-9]+)*$", name):
        findings.append(Finding(where, f"name must be a lowercase kebab-case marketplace name: {name!r}"))
    interface = market.get("interface")
    if not isinstance(interface, dict):
        findings.append(Finding(where, "interface with displayName is required and must be an object"))
    else:
        findings += check_text(interface.get("displayName"), where, "interface.displayName", 80)
    plugins = market.get("plugins")
    if not isinstance(plugins, list):
        return findings + [Finding(where, "plugins must be a list")]
    source = "./" + plugin_root.resolve().relative_to(repo_root.resolve()).as_posix()
    entries = [e for e in plugins if isinstance(e, dict) and _source_path(e.get("source")) == source]
    if len(entries) != 1:
        return findings + [Finding(where, f"needs exactly one plugin entry with local source path {source!r}")]
    entry = entries[0]
    if entry["source"].get("source") != "local":
        findings.append(Finding(where, 'source.source must be "local" for the package in this repository'))
    if entry.get("name") != manifest.get("name"):
        findings.append(Finding(where, f"name {entry.get('name')!r} differs from plugin.json {manifest.get('name')!r}"))
    policy = entry.get("policy")
    if not isinstance(policy, dict):
        findings.append(Finding(where, "policy with installation and authentication is required"))
    else:
        if policy.get("installation") not in INSTALLATION_POLICIES:
            findings.append(Finding(where, f"policy.installation must be one of {', '.join(INSTALLATION_POLICIES)}"))
        if policy.get("authentication") not in AUTHENTICATION_POLICIES:
            findings.append(
                Finding(where, f"policy.authentication must be one of {', '.join(AUTHENTICATION_POLICIES)}")
            )
    extension = openai_extension(manifest)
    listing = extension.get("interface") if isinstance(extension, dict) else None
    listed = listing.get("category") if isinstance(listing, dict) else None
    category = entry.get("category")
    if category not in CATEGORIES:
        findings.append(Finding(where, f"category must be one of {', '.join(CATEGORIES)}; got {category!r}"))
    elif listed and category != listed:
        findings.append(Finding(where, f"category {category!r} differs from the listing's {listed!r}"))
    return findings


def _source_path(source: object) -> str | None:
    if isinstance(source, dict) and isinstance(source.get("path"), str):
        return source["path"].rstrip("/")
    return None
