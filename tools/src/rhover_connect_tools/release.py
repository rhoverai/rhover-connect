"""Version and tag the Agent Plugin and the SDKs. Publishes nothing.

A release is a version bump reviewed and merged like any other change,
followed by an annotated git tag on the merged commit: ``plugin-v<version>``
for the Agent Plugin (``plugin/plugin.json``), ``sdk-v<version>`` for the
JavaScript and Python SDKs, which share one version. No package registry,
marketplace, directory or GitHub release is touched: publishing waits for the
owner (CONTRIBUTING.md, "Releasing").

  rc-release [--target plugin|sdk] bump patch|minor|major|<X.Y.Z>
                                              edit the version files for a release PR
  rc-release [--target plugin|sdk] check      confirm the version can be tagged
  rc-release [--target plugin|sdk] tag [--push]
                                              tag HEAD when the version is new
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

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
]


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

    The version files must agree, the generated code must match the
    documents, from 1.0.0 on the major version must equal the contract
    version, and breaking changes since the last SDK release need the
    version bump they call for.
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
    major = parse_version(version)[0]
    contract = json.loads((repo / codegen.SURFACE_OUT).read_text()).get("contractVersion")
    if major >= 1 and str(major) != contract:
        return "", f"SDK {version} must have major version {contract}, the contract version (0.x is pre-release only)"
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
    tag, problem = check(repo) if target == "plugin" else check_sdk(repo)
    if problem:
        print(problem, file=sys.stderr)
        return 1
    prefix = TAG_PREFIX if target == "plugin" else SDK_TAG_PREFIX
    if tag in plugin_tags(repo, prefix):
        tagged = git(repo, "rev-list", "-n", "1", tag).strip()
        print(f"{tag} already released at {tagged[:12]}; nothing to tag")
        return 0
    if target == "plugin":
        skills, _ = discover_skills(repo / "plugin")
        message = f"Rhover Agent Plugin {tag[len(TAG_PREFIX) :]}\n\nSkills: " + ", ".join(s.name for s in skills)
    else:
        message = (
            f"Rhover SDKs {tag[len(SDK_TAG_PREFIX) :]}\n\n"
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
        "--target", choices=["plugin", "sdk"], default="plugin", help="the Agent Plugin (default) or the SDKs"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    bump_cmd = sub.add_parser("bump", help="set the next version in the target's version files")
    bump_cmd.add_argument("how", help="major, minor, patch or an explicit X.Y.Z")
    sub.add_parser("check", help="confirm HEAD's plugin version can be tagged")
    tag_cmd = sub.add_parser("tag", help="create the plugin-v<version> tag on HEAD if it is new")
    tag_cmd.add_argument("--push", action="store_true", help="push the new tag to origin")
    args = parser.parse_args(argv)
    repo = args.repo.resolve()
    manifest = repo / "plugin" / "plugin.json"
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


if __name__ == "__main__":
    sys.exit(main())
