"""rc-sdk: generate, synchronize and check the SDKs. Publishes nothing.

rc-sdk generate [--check]             write (or check) the generated SDK surface
rc-sdk sync --url URL | --file PATH --commit SHA [--check]
                                      vendor a newer upstream partner document
rc-sdk compat [--base REF] [--report-only]
                                      compare the SDK surface with a released one
rc-sdk mock [--port N] [--mode test|live]
                                      serve the local mock of the API
rc-sdk examples [--language L]        check doc embeds and run every example
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

from . import codegen, compat, examples, mock, openapi, sync
from .openapi import SchemaError

DOCS = [
    "docs",
    "packages/sdk-js/README.md",
    "packages/embed/README.md",
    "packages/react/README.md",
    "python/README.md",
    "README.md",
]


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], check=check, capture_output=True, text=True)


def sdk_version(repo: Path, ref: str | None = None) -> str | None:
    """The SDK version in the working tree, or at a git ref."""
    if ref is None:
        return json.loads((repo / "packages/sdk-js/package.json").read_text())["version"]
    shown = git(repo, "show", f"{ref}:packages/sdk-js/package.json", check=False)
    return json.loads(shown.stdout)["version"] if shown.returncode == 0 else None


def surface_at(repo: Path, ref: str) -> dict | None:
    shown = git(repo, "show", f"{ref}:{codegen.SURFACE_OUT.as_posix()}", check=False)
    return json.loads(shown.stdout) if shown.returncode == 0 else None


def cmd_generate(repo: Path, check: bool) -> int:
    api = openapi.load(repo)
    if check:
        stale = codegen.stale(repo, api)
        for path in stale:
            print(f"stale: {path}")
        if stale:
            print("The generated SDK code differs from the documents: run `uv run rc-sdk generate` and commit.")
            return 1
        print(f"ok: generated SDK code matches the documents ({len(api.operations)} operations)")
        return 0
    written = codegen.write(repo, api)
    for path in written:
        print(f"wrote {path}")
    print(f"{len(api.operations)} operations; {len(written)} file(s) changed")
    return 0


def cmd_sync(repo: Path, args: argparse.Namespace) -> int:
    if args.url:
        data = sync.fetch(args.url)
        source = {"kind": "published", "url": args.url}
    else:
        if not args.commit or not re.fullmatch(r"[0-9a-f]{40}", args.commit):
            print("--file needs --commit with the full source commit SHA", file=sys.stderr)
            return 2
        data = Path(args.file).read_bytes()
        source = {
            "kind": "repository",
            "repository": args.repository,
            "path": "api/openapi/partner.json",
            "commit": args.commit,
        }
    result = sync.sync(repo, data, source, write=not args.check)
    print(json.dumps(result.as_dict(), indent=2))
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        delimiter = f"EOF_{secrets.token_hex(16)}"
        with open(output, "a") as fh:
            fh.write(f"changed={'true' if result.changed else 'false'}\nsha256={result.sha256}\n")
            fh.write(f"written<<{delimiter}\n" + "".join(f"{path}\n" for path in result.written) + f"{delimiter}\n")
    return 1 if (args.check and result.changed) else 0


def cmd_compat(repo: Path, base: str | None, report_only: bool) -> int:
    if base is None:
        from .release import SDK_TAG_PREFIX, parse_version, plugin_tags

        tags = sorted(plugin_tags(repo, SDK_TAG_PREFIX), key=lambda t: parse_version(t[len(SDK_TAG_PREFIX) :]))
        if not tags:
            print("ok: no SDK release yet (no sdk-v* tag), so nothing to stay compatible with")
            return 0
        base = tags[-1]
    old = surface_at(repo, base)
    if old is None:
        print(f"ok: {base} has no SDK surface, so nothing to compare")
        return 0
    new = json.loads((repo / codegen.SURFACE_OUT).read_text())
    changes = compat.compare(old, new)
    base_version = sdk_version(repo, base) or "0.0.0"
    current = sdk_version(repo) or "0.0.0"
    needed = compat.required_bump(changes, base_version)
    for change in changes:
        print(change)
    broken = compat.breaking(changes)
    print(f"{len(changes)} change(s), {len(broken)} breaking, against {base} (SDK {base_version}); this is {current}")
    if broken and not report_only and not compat.bump_satisfied(base_version, current, needed):
        print(
            f"FAIL: breaking changes need a {needed} version bump from {base_version}: "
            "run `uv run rc-release --target sdk bump " + needed + "`"
        )
        return 1
    return 0


def cmd_examples(repo: Path, language: str | None, verbose: bool) -> int:
    docs: list[Path] = []
    for entry in DOCS:
        path = repo / entry
        docs += sorted(path.rglob("*.md")) if path.is_dir() else [path] if path.is_file() else []
    problems = examples.check_embeds(repo, docs, examples.load_manifest(repo))
    for problem in problems:
        print(f"embed: {problem}")
    failures = examples.run_examples(repo, language, verbose)
    for failure in failures:
        print(f"FAIL {failure}")
    if problems or failures:
        return 1
    print("ok: every example matches its documentation and runs")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate", help="write the generated SDK code and surface")
    gen.add_argument("--check", action="store_true", help="fail if the committed files are stale")
    sy = sub.add_parser("sync", help="vendor a newer upstream partner document")
    src = sy.add_mutually_exclusive_group(required=True)
    src.add_argument("--url", help="Rhover's published document (https)")
    src.add_argument("--file", help="a partner.json from a checkout of Rhover's API repository")
    sy.add_argument("--commit", help="with --file: the commit it was read at")
    sy.add_argument("--repository", default="rhoverai/rhover-go (private)", help="with --file: its repository")
    sy.add_argument("--check", action="store_true", help="only report whether upstream differs")
    co = sub.add_parser("compat", help="compare the SDK surface with a released version")
    co.add_argument("--base", help="git ref to compare with (default: the latest sdk-v* tag)")
    co.add_argument("--report-only", action="store_true", help="never fail, only list the changes")
    mo = sub.add_parser("mock", help="serve the local mock of the API")
    mo.add_argument("--port", type=int, default=0)
    mo.add_argument("--mode", choices=["test", "live"], default="test")
    ex = sub.add_parser("examples", help="check doc embeds and run every example against the mock")
    ex.add_argument("--language", choices=["typescript", "python", "shell"])
    ex.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    repo = args.repo.resolve()
    try:
        if args.command == "generate":
            return cmd_generate(repo, args.check)
        if args.command == "sync":
            return cmd_sync(repo, args)
        if args.command == "compat":
            return cmd_compat(repo, args.base, args.report_only)
        if args.command == "mock":
            mock.serve(repo, args.port, args.mode)
            return 0
        return cmd_examples(repo, args.language, args.verbose)
    except SchemaError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
