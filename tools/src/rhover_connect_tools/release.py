"""Version and tag the Agent Plugin, the SDKs and the embeddable components; build the OpenAI submission package.

Publishes nothing.

A release is a version bump reviewed and merged like any other change,
followed by an annotated git tag on the merged commit: ``plugin-v<version>``
for the Agent Plugin (``plugin/plugin.json``), ``sdk-v<version>`` for the
JavaScript and Python SDKs, which share one version, and ``embed-v<version>``
for ``@rhover/embed`` and ``@rhover/react``, which share one version and whose
hosted script is committed per version with its integrity hash
(``packages/embed/releases/``). No package registry, CDN, marketplace,
directory or GitHub release is touched: publishing waits for the owner
(CONTRIBUTING.md, "Releasing").

  rc-release [--target plugin|sdk|embed] bump patch|minor|major|<X.Y.Z>
                                              edit the version files for a release PR
                                              (embed: also build and hash the script)
  rc-release --target embed build             rebuild the current, untagged version's script
  rc-release [--target plugin|sdk|embed] check
                                              confirm the version can be tagged
  rc-release [--target plugin|sdk|embed] tag [--push]
                                              tag HEAD when the version is new
  rc-release --target openai build [--out DIR]
                                              build and check dist/openai/<name>-<version>.zip
  rc-release --target openai check [ZIP]      check a submission ZIP offline (default: build one
                                              in a temporary directory and check it)

The OpenAI target takes the plugin's version and never tags, uploads or
connects to anything (openai_submission.py).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from types import ModuleType

from .validate import SEMVER, discover_skills, validate_plugin

TAG_PREFIX = "plugin-v"
SDK_TAG_PREFIX = "sdk-v"
# Every file holding the SDK version, and the pattern of the version in it.
SDK_VERSION_FILES = [
    ("packages/sdk-js/package.json", r'(\A\{[^{}]*?"version"\s*:\s*")([^"]*)(")'),
    ("packages/sdk-js/src/version.ts", r'(export const VERSION = ")([^"]*)(")'),
    ("python/pyproject.toml", r'(\[project\][^\[]*?\nversion = ")([^"]*)(")'),
    ("python/src/rhover/_version.py", r'(VERSION = ")([^"]*)(")'),
    ("package-lock.json", r'("packages/sdk-js": \{\s*"name": "@rhover/sdk",\s*"version": ")([^"]*)(")'),
    ("uv.lock", r'(name = "rhover"\nversion = ")([^"]*)("\nsource = \{ editable = "python" \})'),
    # The install commands in the guides: from this repository, pinned to the release tag.
    (
        "docs/backend-rest.md",
        r"(git clone --depth 1 --branch sdk-v)(\S+)( https://github\.com/rhoverai/rhover-connect\n)",
    ),
    ("docs/python.md", r'(git\+https://github\.com/rhoverai/rhover-connect@sdk-v)([^#"\s]+)(#subdirectory=python")'),
]


EMBED_TAG_PREFIX = "embed-v"
# Every place holding the embed version (a file may hold it more than once).
EMBED_VERSION_FILES = [
    ("packages/embed/package.json", r'(\A\{[^{}]*?"version"\s*:\s*")([^"]*)(")'),
    ("packages/embed/src/version.ts", r'(export const VERSION = ")([^"]*)(")'),
    ("packages/react/package.json", r'(\A\{[^{}]*?"version"\s*:\s*")([^"]*)(")'),
    ("packages/react/package.json", r'("@rhover/embed"\s*:\s*")([^"]*)(")'),
    ("package-lock.json", r'("packages/embed": \{\s*"name": "@rhover/embed",\s*"version": ")([^"]*)(")'),
    ("package-lock.json", r'("packages/react": \{\s*"name": "@rhover/react",\s*"version": ")([^"]*)(")'),
    ("package-lock.json", r'("packages/react": \{[^}]*?"dependencies": \{\s*"@rhover/embed": ")([^"]*)(")'),
]
EMBED_MANIFEST = Path("packages/embed/releases/manifest.json")
EMBED_BUILT = Path("packages/embed/dist/script/rhover.js")
# The copy-and-paste script tag in documentation and examples.
EMBED_SNIPPET = re.compile(
    r'https://rhover\.ai/embed/v(?P<version>[^/"]+)/rhover\.js" integrity="(?P<integrity>sha384-[^"]*)"'
)


def parse_version(version: str) -> tuple[int, int, int, tuple]:
    match = SEMVER.match(version)
    if not match:
        raise ValueError(f"not a Semantic Version: {version!r}")
    major, minor, patch, pre, _build = match.groups()
    # A release outranks its prereleases (SemVer 2.0.0 section 11).
    pre_key: tuple = (1,) if pre is None else (0, *(_pre_part(p) for p in pre.split(".")))
    return int(major), int(minor), int(patch), pre_key


def _pre_part(part: str) -> tuple[int, int | str]:
    return (0, int(part)) if part.isdigit() else (1, part)


def bump(version: str, how: str) -> str:
    if SEMVER.match(how):
        if parse_version(how) <= parse_version(version):
            raise ValueError(f"{how} is not newer than {version}")
        return how
    major, minor, patch, _ = parse_version(version)
    if how == "major":
        return f"{major + 1}.0.0"
    if how == "minor":
        return f"{major}.{minor + 1}.0"
    if how == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ValueError(f"bump must be major, minor, patch or a version, got {how!r}")


def read_version(manifest_path: Path) -> str:
    return json.loads(manifest_path.read_text())["version"]


def write_version(manifest_path: Path, version: str) -> None:
    """Replace only the version value, keeping the file's formatting."""
    text = manifest_path.read_text()
    new, count = re.subn(r'("version"\s*:\s*")[^"]*(")', rf"\g<1>{version}\g<2>", text, count=1)
    if count != 1:
        raise ValueError(f"{manifest_path} has no version field")
    manifest_path.write_text(new)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def plugin_tags(repo: Path, prefix: str = TAG_PREFIX) -> list[str]:
    tags = git(repo, "tag", "--list", f"{prefix}*").split()
    return [t for t in tags if SEMVER.match(t[len(prefix) :])]


def sdk_versions(repo: Path) -> dict[str, str | None]:
    """The SDK version each version file states (None: the file or the pattern is missing)."""
    found: dict[str, str | None] = {}
    for rel, pattern in SDK_VERSION_FILES:
        path = repo / rel
        match = re.search(pattern, path.read_text()) if path.is_file() else None
        found[rel] = match.group(2) if match else None
    return found


def write_sdk_version(repo: Path, version: str) -> None:
    for rel, pattern in SDK_VERSION_FILES:
        path = repo / rel
        text, count = re.subn(pattern, rf"\g<1>{version}\g<3>", path.read_text(), count=1)
        if count != 1:
            raise ValueError(f"{rel}: no SDK version found")
        path.write_text(text)


def check_sdk(repo: Path) -> tuple[str, str | None]:
    """Return (tag, problem) for HEAD's SDK version, as check() does for the plugin.

    The version files must agree, the generated code (including the
    contract version the package metadata declares) must match the
    documents, and breaking changes since the last SDK release, a contract
    version change among them, need the version bump they call for.
    """
    from . import codegen, compat, openapi
    from .sdk import surface_at

    versions = sdk_versions(repo)
    distinct = {v for v in versions.values()}
    if None in distinct or len(distinct) != 1:
        return "", "the SDK version files disagree: " + ", ".join(f"{k}={v}" for k, v in versions.items())
    version = distinct.pop()
    assert version is not None
    if not SEMVER.match(version):
        return "", f"not a Semantic Version: {version!r}"
    stale = codegen.stale(repo, openapi.load(repo))
    if stale:
        return "", "generated SDK code is stale: " + ", ".join(str(p) for p in stale)
    tag = SDK_TAG_PREFIX + version
    existing = plugin_tags(repo, SDK_TAG_PREFIX)
    if tag in existing:
        return tag, None
    newer = [t for t in existing if parse_version(t[len(SDK_TAG_PREFIX) :]) > parse_version(version)]
    if newer:
        return tag, f"{version} is older than released {', '.join(sorted(newer))}"
    if existing:
        last = max(existing, key=lambda t: parse_version(t[len(SDK_TAG_PREFIX) :]))
        old = surface_at(repo, last)
        if old is not None:
            new = json.loads((repo / codegen.SURFACE_OUT).read_text())
            changes = compat.compare(old, new)
            base = last[len(SDK_TAG_PREFIX) :]
            needed = compat.required_bump(changes, base)
            if compat.breaking(changes) and not compat.bump_satisfied(base, version, needed):
                listed = "\n".join(str(c) for c in compat.breaking(changes))
                return tag, f"breaking changes since {last} need a {needed} bump from {base}:\n{listed}"
    return tag, None


def embed_versions(repo: Path) -> list[tuple[str, str | None]]:
    """The embed version each place states (None: the file or the pattern is missing)."""
    found: list[tuple[str, str | None]] = []
    for rel, pattern in EMBED_VERSION_FILES:
        path = repo / rel
        match = re.search(pattern, path.read_text()) if path.is_file() else None
        found.append((rel, match.group(2) if match else None))
    return found


def embed_version(repo: Path) -> tuple[str | None, str | None]:
    """(version, problem): the one version every place agrees on."""
    found = embed_versions(repo)
    distinct = {v for _, v in found}
    if None in distinct or len(distinct) != 1:
        return None, "the embed version files disagree: " + ", ".join(f"{k}={v}" for k, v in found)
    version = distinct.pop()
    if version is None or not SEMVER.match(version):
        return None, f"not a Semantic Version: {version!r}"
    return version, None


def write_embed_version(repo: Path, version: str) -> None:
    for rel, pattern in EMBED_VERSION_FILES:
        path = repo / rel
        text, count = re.subn(pattern, rf"\g<1>{version}\g<3>", path.read_text(), count=1)
        if count != 1:
            raise ValueError(f"{rel}: no embed version found")
        path.write_text(text)


def file_hashes(data: bytes) -> dict[str, object]:
    return {
        "integrity": "sha384-" + base64.b64encode(hashlib.sha384(data).digest()).decode(),
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
    }


def snippet_files(repo: Path) -> list[Path]:
    """Tracked text files that show the hosted script's tag."""
    out = git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    files = []
    for rel in out.split("\0"):
        path = repo / rel
        if not rel or not path.is_file() or rel.startswith("packages/embed/releases/"):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if EMBED_SNIPPET.search(text):
            files.append(path)
    return files


def sync_embed_snippets(repo: Path, version: str, integrity: str) -> list[str]:
    """Point every shown script tag at this version and its integrity hash."""
    changed = []
    for path in snippet_files(repo):
        text = path.read_text(encoding="utf-8")
        new = EMBED_SNIPPET.sub(f'https://rhover.ai/embed/v{version}/rhover.js" integrity="{integrity}"', text)
        if new != text:
            path.write_text(new, encoding="utf-8")
            changed.append(path.relative_to(repo).as_posix())
    return changed


def build_embed(repo: Path) -> int:
    """Build the script, write the current version's release file and entry, and update the shown tags."""
    version, problem = embed_version(repo)
    if problem:
        print(problem, file=sys.stderr)
        return 1
    assert version is not None
    if EMBED_TAG_PREFIX + version in plugin_tags(repo, EMBED_TAG_PREFIX):
        print(f"embed {version} is released (tagged); bump the version first", file=sys.stderr)
        return 1
    for script in ("build", "release"):
        subprocess.run(["npm", "run", script, "--workspace", "@rhover/embed"], cwd=repo, check=True)
    manifest = json.loads((repo / EMBED_MANIFEST).read_text())
    changed = sync_embed_snippets(repo, version, manifest["versions"][version]["integrity"])
    print(f"embed {version}: {manifest['versions'][version]['integrity']}; script tags updated in {changed or 'none'}")
    return 0


def check_embed(repo: Path) -> tuple[str, str | None]:
    """Return (tag, problem) for HEAD's embed version.

    Every released file must match its manifest entry and, once tagged, stay
    byte for byte what the tag holds. The current version's file must be what
    the sources build (``npm run build`` first), tagged or not. Every shown
    script tag must name the current version with its integrity hash.
    """
    version, problem = embed_version(repo)
    if problem:
        return "", problem
    assert version is not None
    manifest_path = repo / EMBED_MANIFEST
    if not manifest_path.is_file():
        return "", f"{EMBED_MANIFEST} is missing: run rc-release --target embed build"
    versions = json.loads(manifest_path.read_text())["versions"]
    if version not in versions:
        return "", f"{EMBED_MANIFEST} has no entry for {version}: run rc-release --target embed build"
    for released, entry in versions.items():
        path = repo / "packages/embed" / entry["file"]
        if entry["file"] != f"releases/{released}/rhover.js" or entry["path"] != f"/embed/v{released}/rhover.js":
            return "", f"{EMBED_MANIFEST}: {released} names the wrong file or address"
        if not path.is_file():
            return "", f"{path.relative_to(repo)} is missing"
        hashes = file_hashes(path.read_bytes())
        if any(entry[k] != v for k, v in hashes.items()):
            return "", f"{path.relative_to(repo)} does not match its entry in {EMBED_MANIFEST}"
    tags = plugin_tags(repo, EMBED_TAG_PREFIX)
    for tag in tags:
        released = tag[len(EMBED_TAG_PREFIX) :]
        rel = f"packages/embed/releases/{released}/rhover.js"
        shown = subprocess.run(["git", "-C", str(repo), "show", f"{tag}:{rel}"], capture_output=True, check=False)
        if shown.returncode != 0 or released not in versions:
            return "", f"{tag} was released but {rel} or its manifest entry is gone"
        if shown.stdout != (repo / rel).read_bytes():
            return "", f"{rel} changed after {tag}: a released script never changes; bump the version"
    tag = EMBED_TAG_PREFIX + version
    newer = [t for t in tags if parse_version(t[len(EMBED_TAG_PREFIX) :]) > parse_version(version)]
    if newer:
        return tag, f"{version} is older than released {', '.join(sorted(newer))}"
    built = repo / EMBED_BUILT
    if not built.is_file():
        return tag, f"{EMBED_BUILT} is missing: run npm run build --workspace @rhover/embed first"
    if built.read_bytes() != (repo / f"packages/embed/releases/{version}/rhover.js").read_bytes():
        if tag in tags:
            return tag, f"the sources changed since {tag}: bump the version"
        return tag, f"the sources no longer build releases/{version}/rhover.js: run rc-release --target embed build"
    integrity = versions[version]["integrity"]
    for path in snippet_files(repo):
        for match in EMBED_SNIPPET.finditer(path.read_text(encoding="utf-8")):
            if (match["version"], match["integrity"]) != (version, integrity):
                rel = path.relative_to(repo).as_posix()
                return tag, f"{rel} shows v{match['version']} {match['integrity']}: run rc-release --target embed build"
    return tag, None


def check(repo: Path) -> tuple[str, str | None]:
    """Return (tag, problem) for HEAD's plugin version.

    An already existing tag is not a problem: that version was released
    earlier and HEAD simply carries no new release. A version older than the
    newest released one is.
    """
    plugin = repo / "plugin"
    errors = [f for f in validate_plugin(plugin, repo / "schemas" / "agent-plugins", repo) if f.level == "error"]
    if errors:
        return "", "plugin validation failed:\n" + "\n".join(str(e) for e in errors)
    version = read_version(plugin / "plugin.json")
    tag = TAG_PREFIX + version
    existing = plugin_tags(repo)
    if tag in existing:
        return tag, None
    newer = [t for t in existing if parse_version(t[len(TAG_PREFIX) :]) > parse_version(version)]
    if newer:
        return tag, f"{version} is older than released {', '.join(sorted(newer))}"
    return tag, None


def tag_release(repo: Path, push: bool, target: str = "plugin") -> int:
    checks = {"plugin": check, "sdk": check_sdk, "embed": check_embed}
    tag, problem = checks[target](repo)
    if problem:
        print(problem, file=sys.stderr)
        return 1
    prefix = {"plugin": TAG_PREFIX, "sdk": SDK_TAG_PREFIX, "embed": EMBED_TAG_PREFIX}[target]
    if tag in plugin_tags(repo, prefix):
        tagged = git(repo, "rev-list", "-n", "1", tag).strip()
        print(f"{tag} already released at {tagged[:12]}; nothing to tag")
        return 0
    if target == "plugin":
        skills, _ = discover_skills(repo / "plugin")
        message = f"Rhover Agent Plugin {tag[len(TAG_PREFIX) :]}\n\nSkills: " + ", ".join(s.name for s in skills)
    elif target == "embed":
        version = tag[len(EMBED_TAG_PREFIX) :]
        entry = json.loads((repo / EMBED_MANIFEST).read_text())["versions"][version]
        message = (
            f"Rhover embed {version}\n\nHosted script: {entry['path']} (packages/embed/{entry['file']})\n"
            f"Integrity: {entry['integrity']}\nSHA-256: {entry['sha256']}\n\n"
            "@rhover/embed (packages/embed) and @rhover/react (packages/react). Not published."
        )
    else:
        from . import codegen

        contract = json.loads((repo / codegen.SURFACE_OUT).read_text())["contractVersion"]
        message = (
            f"Rhover SDKs {tag[len(SDK_TAG_PREFIX) :]}\n\nContract version: {contract}\n\n"
            "@rhover/sdk (packages/sdk-js) and rhover (python), generated from openapi/. Not published."
        )
    git(repo, "tag", "-a", tag, "-m", message)
    print(f"tagged {tag}")
    if push:
        git(repo, "push", "origin", f"refs/tags/{tag}")
        print(f"pushed {tag}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument(
        "--target",
        choices=["plugin", "sdk", "embed", "openai"],
        default="plugin",
        help="the Agent Plugin (default), the SDKs, the embeddable components or the OpenAI submission package",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    bump_cmd = sub.add_parser("bump", help="set the next version in the target's version files")
    bump_cmd.add_argument("how", help="major, minor, patch or an explicit X.Y.Z")
    check_cmd = sub.add_parser("check", help="confirm HEAD's version can be tagged (openai: check a submission ZIP)")
    check_cmd.add_argument("zip", nargs="?", type=Path, help="openai only: the submission ZIP to check")
    build_cmd = sub.add_parser(
        "build", help="embed: rebuild and hash the untagged version's script; openai: build and check the OpenAI ZIP"
    )
    build_cmd.add_argument("--out", type=Path, help="openai only: output directory (default: <repo>/dist/openai)")
    tag_cmd = sub.add_parser("tag", help="create the plugin-v<version> tag on HEAD if it is new")
    tag_cmd.add_argument("--push", action="store_true", help="push the new tag to origin")
    args = parser.parse_args(argv)
    repo = args.repo.resolve()
    manifest = repo / "plugin" / "plugin.json"
    if args.target == "openai":
        return openai_main(repo, args)
    if getattr(args, "zip", None) is not None or getattr(args, "out", None) is not None:
        parser.error("a ZIP argument and --out apply only to --target openai")
    if args.target == "embed":
        return embed_main(repo, args)
    if args.command == "build":
        parser.error("build applies only to --target embed or openai")
    if args.target == "sdk":
        return sdk_main(repo, args)

    if args.command == "bump":
        current = read_version(manifest)
        new = bump(current, args.how)
        write_version(manifest, new)
        marketplace = repo / ".claude-plugin" / "marketplace.json"
        if marketplace.is_file():
            write_version(marketplace, new)
        print(f"plugin version {current} -> {new} (plugin.json and the Claude Code marketplace entry)")
        return 0
    if args.command == "check":
        tag, problem = check(repo)
        if problem:
            print(problem, file=sys.stderr)
            return 1
        released = tag in plugin_tags(repo)
        print(f"ok: {tag} {'already released' if released else 'will be tagged when this commit reaches main'}")
        return 0
    return tag_release(repo, args.push)


def embed_main(repo: Path, args: argparse.Namespace) -> int:
    if args.command == "bump":
        current, problem = embed_version(repo)
        if problem:
            print(problem, file=sys.stderr)
            return 1
        assert current is not None
        new = bump(current, args.how)
        write_embed_version(repo, new)
        print(f"embed version {current} -> {new} ({', '.join(sorted({rel for rel, _ in EMBED_VERSION_FILES}))})")
        return build_embed(repo)
    if args.command == "build":
        return build_embed(repo)
    if args.command == "check":
        tag, problem = check_embed(repo)
        if problem:
            print(problem, file=sys.stderr)
            return 1
        released = tag in plugin_tags(repo, EMBED_TAG_PREFIX)
        print(f"ok: {tag} {'already released' if released else 'will be tagged when this commit reaches main'}")
        return 0
    return tag_release(repo, args.push, "embed")


def sdk_main(repo: Path, args: argparse.Namespace) -> int:
    if args.command == "bump":
        versions = {v for v in sdk_versions(repo).values()}
        if None in versions or len(versions) != 1:
            print(f"the SDK version files disagree: {sdk_versions(repo)}", file=sys.stderr)
            return 1
        current = versions.pop()
        assert current is not None
        new = bump(current, args.how)
        write_sdk_version(repo, new)
        print(f"SDK version {current} -> {new} ({', '.join(rel for rel, _ in SDK_VERSION_FILES)})")
        return 0
    if args.command == "check":
        tag, problem = check_sdk(repo)
        if problem:
            print(problem, file=sys.stderr)
            return 1
        released = tag in plugin_tags(repo, SDK_TAG_PREFIX)
        print(f"ok: {tag} {'already released' if released else 'will be tagged when this commit reaches main'}")
        return 0
    return tag_release(repo, args.push, "sdk")


def openai_main(repo: Path, args: argparse.Namespace) -> int:
    from . import openai_submission as submission

    if args.command in ("bump", "tag"):
        print("the OpenAI package takes the plugin's version: use --target plugin", file=sys.stderr)
        return 1
    try:
        return _openai_command(repo, args, submission)
    except (OSError, ValueError, KeyError) as exc:
        print(f"cannot build the OpenAI package: {exc}", file=sys.stderr)
        return 1


def _openai_command(repo: Path, args: argparse.Namespace, submission: ModuleType) -> int:
    if args.command == "build":
        path, findings = submission.build_and_check(repo, (args.out or repo / submission.OUT_DIR).resolve())
        return report_submission(repo, path, findings)
    if args.zip is not None:
        zip_path = args.zip.resolve()
        return report_submission(repo, zip_path, submission.check_zip(zip_path, repo / "schemas" / "agent-plugins"))
    with tempfile.TemporaryDirectory(prefix="rhover-openai-build-") as scratch:
        path, findings = submission.build_and_check(repo, Path(scratch))
        return report_submission(repo, path, findings, kept=False)


def report_submission(repo: Path, path: Path, findings: list, kept: bool = True) -> int:
    from .openai_submission import NOT_CHECKED

    for finding in findings:
        print(finding)
    errors = [f for f in findings if f.level == "error"]
    shown = path.relative_to(repo) if kept and path.is_relative_to(repo) else path.name
    print(
        f"{'FAIL' if errors else 'OK'}: {shown}{'' if kept else ' (built in a temporary directory)'}, "
        f"{len(errors)} error(s), {len(findings) - len(errors)} warning(s). Nothing was uploaded."
    )
    print("Not checkable offline; complete in OpenAI's portal or on Rhover's service before submitting:")
    for item in NOT_CHECKED:
        print(f"  - {item}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
