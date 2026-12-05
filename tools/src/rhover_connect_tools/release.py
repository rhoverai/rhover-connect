"""Version and tag the Agent Plugin. Publishes nothing.

A release is a version bump of ``plugin/plugin.json`` reviewed and merged like
any other change, followed by an annotated git tag ``plugin-v<version>`` on
the merged commit. No package registry, marketplace, directory or GitHub
release is touched: publishing waits for the owner (CONTRIBUTING.md, "Releasing").

  rc-release bump patch|minor|major|<X.Y.Z>   edit plugin.json for a release PR
  rc-release check                            confirm the version can be tagged
  rc-release tag [--push]                     tag HEAD when the version is new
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


def plugin_tags(repo: Path) -> list[str]:
    tags = git(repo, "tag", "--list", f"{TAG_PREFIX}*").split()
    return [t for t in tags if SEMVER.match(t[len(TAG_PREFIX) :])]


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


def tag_release(repo: Path, push: bool) -> int:
    tag, problem = check(repo)
    if problem:
        print(problem, file=sys.stderr)
        return 1
    if tag in plugin_tags(repo):
        tagged = git(repo, "rev-list", "-n", "1", tag).strip()
        print(f"{tag} already released at {tagged[:12]}; nothing to tag")
        return 0
    skills, _ = discover_skills(repo / "plugin")
    message = f"Rhover Agent Plugin {tag[len(TAG_PREFIX) :]}\n\nSkills: " + ", ".join(s.name for s in skills)
    git(repo, "tag", "-a", tag, "-m", message)
    print(f"tagged {tag}")
    if push:
        git(repo, "push", "origin", f"refs/tags/{tag}")
        print(f"pushed {tag}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    sub = parser.add_subparsers(dest="command", required=True)
    bump_cmd = sub.add_parser("bump", help="set the next plugin version in plugin.json")
    bump_cmd.add_argument("how", help="major, minor, patch or an explicit X.Y.Z")
    sub.add_parser("check", help="confirm HEAD's plugin version can be tagged")
    tag_cmd = sub.add_parser("tag", help="create the plugin-v<version> tag on HEAD if it is new")
    tag_cmd.add_argument("--push", action="store_true", help="push the new tag to origin")
    args = parser.parse_args(argv)
    repo = args.repo.resolve()
    manifest = repo / "plugin" / "plugin.json"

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


if __name__ == "__main__":
    sys.exit(main())
