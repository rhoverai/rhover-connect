import json
import shutil
import subprocess
from pathlib import Path

import pytest
from rhover_connect_tools import release

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("version", "how", "expected"),
    [
        ("0.1.0", "patch", "0.1.1"),
        ("0.1.9", "minor", "0.2.0"),
        ("1.4.2", "major", "2.0.0"),
        ("0.1.0", "0.3.0", "0.3.0"),
        ("1.0.0-rc.1", "1.0.0", "1.0.0"),
    ],
)
def test_bump(version, how, expected):
    assert release.bump(version, how) == expected


@pytest.mark.parametrize(("version", "how"), [("0.2.0", "0.1.0"), ("0.2.0", "0.2.0"), ("0.1.0", "huge")])
def test_bump_refuses(version, how):
    with pytest.raises(ValueError):
        release.bump(version, how)


def test_prerelease_orders_before_release():
    assert release.parse_version("1.0.0-alpha") < release.parse_version("1.0.0-alpha.1")
    assert release.parse_version("1.0.0-alpha.1") < release.parse_version("1.0.0-beta")
    assert release.parse_version("1.0.0-rc.1") < release.parse_version("1.0.0")


def test_write_version_keeps_formatting(tmp_path):
    path = tmp_path / "plugin.json"
    path.write_text('{\n  "name": "x",\n  "version": "0.1.0",\n  "keywords": ["a"]\n}\n')
    release.write_version(path, "0.2.0")
    assert path.read_text() == '{\n  "name": "x",\n  "version": "0.2.0",\n  "keywords": ["a"]\n}\n'


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path):
    for name in ("plugin", "schemas", ".claude-plugin"):
        shutil.copytree(REPO / name, tmp_path / name)
    shutil.copy(REPO / "LICENSE", tmp_path / "LICENSE")
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.com")
    git(tmp_path, "config", "commit.gpgsign", "false")
    git(tmp_path, "config", "tag.gpgsign", "false")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "init")
    return tmp_path


def commit(repo, message):
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", message)


def test_tag_flow(repo, capsys):
    version = json.loads((repo / "plugin" / "plugin.json").read_text())["version"]
    assert release.main(["--repo", str(repo), "tag"]) == 0
    assert git(repo, "tag").split() == [f"plugin-v{version}"]
    # A later commit without a version bump releases nothing new.
    (repo / "plugin" / "README.md").write_text("changed\n")
    commit(repo, "docs")
    assert release.main(["--repo", str(repo), "tag"]) == 0
    assert "nothing to tag" in capsys.readouterr().out
    # Bumping updates both manifests; the next tag lands on the new commit.
    assert release.main(["--repo", str(repo), "bump", "minor"]) == 0
    market = json.loads((repo / ".claude-plugin" / "marketplace.json").read_text())
    new = json.loads((repo / "plugin" / "plugin.json").read_text())["version"]
    assert market["plugins"][0]["version"] == new
    commit(repo, "release")
    assert release.main(["--repo", str(repo), "tag"]) == 0
    assert f"plugin-v{new}" in git(repo, "tag").split()


def test_older_version_is_refused(repo):
    git(repo, "tag", "plugin-v5.0.0")
    assert release.main(["--repo", str(repo), "check"]) == 1


def test_invalid_plugin_is_not_tagged(repo):
    path = repo / "plugin" / "plugin.json"
    data = json.loads(path.read_text())
    data["name"] = "Bad Name"
    path.write_text(json.dumps(data))
    assert release.main(["--repo", str(repo), "tag"]) == 1
    assert git(repo, "tag") == ""


@pytest.mark.parametrize("target", [[], ["--target", "plugin"], ["--target", "sdk"]])
def test_build_is_a_usage_error_outside_embed_and_openai(repo, capsys, target):
    with pytest.raises(SystemExit) as exc:
        release.main(["--repo", str(repo), *target, "build"])
    assert exc.value.code == 2
    assert "build applies only to --target embed or openai" in capsys.readouterr().err
    assert git(repo, "tag") == ""


@pytest.fixture
def sdk_repo(repo):
    for rel in ("openapi", "packages/sdk-js/src", "python/src"):
        shutil.copytree(REPO / rel, repo / rel)
    (repo / "docs").mkdir(exist_ok=True)
    for rel in (
        "packages/sdk-js/package.json",
        "python/pyproject.toml",
        "package-lock.json",
        "uv.lock",
        "docs/backend-rest.md",
        "docs/python.md",
    ):
        shutil.copy(REPO / rel, repo / rel)
    commit(repo, "sdk")
    return repo


def test_sdk_bump_updates_every_version_file(sdk_repo):
    before = set(release.sdk_versions(sdk_repo).values())
    assert len(before) == 1 and None not in before
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "bump", "minor"]) == 0
    after = set(release.sdk_versions(sdk_repo).values())
    assert after == {release.bump(before.pop(), "minor")}
    lock = json.loads((sdk_repo / "package-lock.json").read_text())
    version = after.pop()
    assert lock["packages"]["packages/sdk-js"]["version"] == version
    # The guides install from this repository at the release tag, so the tag they name moves with the version.
    assert (
        f"--branch sdk-v{version} https://github.com/rhoverai/rhover-connect"
        in (sdk_repo / "docs/backend-rest.md").read_text()
    )
    assert f"rhover-connect@sdk-v{version}#subdirectory=python" in (sdk_repo / "docs/python.md").read_text()


def test_the_guides_never_show_a_bare_registry_install():
    """Nothing is published yet: the guides install the SDKs from this repository, at the release tag."""
    for rel in ("docs/backend-rest.md", "docs/python.md", "packages/sdk-js/README.md", "python/README.md", "README.md"):
        for line in (REPO / rel).read_text().splitlines():
            command = line.strip().split("#")[0].strip()
            assert not command.startswith(("npm install @rhover", "npm i @rhover", "pip install rhover")), (
                f"{rel}: {line}"
            )
            assert not command.startswith(("yarn add @rhover", "pnpm add @rhover", "uv add rhover")), f"{rel}: {line}"


def test_sdk_versions_must_agree(sdk_repo):
    path = sdk_repo / "python/src/rhover/_version.py"
    path.write_text(path.read_text().replace('VERSION = "', 'VERSION = "9'))
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "check"]) == 1


def test_sdk_tag_flow_and_breaking_changes_need_a_bump(sdk_repo, capsys):
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "tag"]) == 0
    version = release.sdk_versions(sdk_repo)["python/src/rhover/_version.py"]
    assert f"sdk-v{version}" in git(sdk_repo, "tag").split()
    # A breaking change to the surface (an operation removed) needs the next minor before 1.0.
    surface = json.loads((sdk_repo / "openapi/sdk-surface.json").read_text())
    path = sdk_repo / "openapi/partner.json"
    doc = json.loads(path.read_text())
    del doc["paths"]["/v1/agent/operations/request.own.get"]
    path.write_text(json.dumps(doc))
    from rhover_connect_tools import codegen, openapi

    codegen.write(sdk_repo, openapi.load(sdk_repo))
    assert json.loads((sdk_repo / "openapi/sdk-surface.json").read_text()) != surface
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "bump", "patch"]) == 0
    commit(sdk_repo, "break")
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "check"]) == 1
    assert "operation removed" in capsys.readouterr().err
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "bump", "minor"]) == 0
    commit(sdk_repo, "bump")
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "check"]) == 0


def test_sdk_check_refuses_stale_generated_code(sdk_repo):
    path = sdk_repo / "packages/sdk-js/src/generated/operations.ts"
    path.write_text(path.read_text() + "// edited\n")
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "check"]) == 1


def edit_document(repo, edit):
    from rhover_connect_tools import codegen, openapi

    path = repo / "openapi/partner.json"
    doc = json.loads(path.read_text())
    edit(doc)
    path.write_text(json.dumps(doc))
    codegen.write(repo, openapi.load(repo))


def sdk(repo, *args):
    from rhover_connect_tools import sdk as rc_sdk

    return rc_sdk.main(["--repo", str(repo), *args])


def release_sdk_1_2_0(repo):
    release.write_sdk_version(repo, "1.2.0")
    commit(repo, "1.2.0")
    assert release.main(["--repo", str(repo), "--target", "sdk", "tag"]) == 0
    assert "Contract version: 1" in git(repo, "tag", "--list", "--format=%(contents)", "sdk-v1.2.0")


def declared_contracts(repo):
    import tomllib

    js = json.loads((repo / "packages/sdk-js/package.json").read_text())["rhover"]["contractVersion"]
    py = tomllib.loads((repo / "python/pyproject.toml").read_text())["tool"]["rhover"]["contract-version"]
    return js, py


def test_an_sdk_break_under_the_same_contract_takes_a_major_bump_from_1_x(sdk_repo, capsys):
    release_sdk_1_2_0(sdk_repo)
    # A mutation's operationId turns optional: the HTTP contract stays version 1,
    # but the SDK stops retrying lost answers, which breaks code written against 1.2.0.
    edit_document(
        sdk_repo,
        lambda d: d["paths"]["/v1/agent/operations/request.own.match"]["post"]["requestBody"]["content"][
            "application/json"
        ]["schema"]["required"].remove("operationId"),
    )
    assert json.loads((sdk_repo / "openapi/sdk-surface.json").read_text())["contractVersion"] == "1"
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "bump", "minor"]) == 0
    commit(sdk_repo, "break the SDK surface")
    assert sdk(sdk_repo, "compat") == 1
    assert "need a major version bump from 1.2.0" in capsys.readouterr().out
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "check"]) == 1
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "bump", "major"]) == 0
    commit(sdk_repo, "2.0.0")
    assert release.sdk_versions(sdk_repo)["packages/sdk-js/package.json"] == "2.0.0"
    assert sdk(sdk_repo, "compat") == 0
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "check"]) == 0
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "tag"]) == 0
    assert "Contract version: 1" in git(sdk_repo, "tag", "--list", "--format=%(contents)", "sdk-v2.0.0")
    assert declared_contracts(sdk_repo) == ("1", "1")


def test_a_contract_version_change_needs_a_major_bump_from_1_x(sdk_repo, capsys):
    release_sdk_1_2_0(sdk_repo)
    edit_document(sdk_repo, lambda d: d["components"]["parameters"]["ContractVersion1"]["schema"].update(const="2"))
    assert declared_contracts(sdk_repo) == ("2", "2")
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "bump", "minor"]) == 0
    commit(sdk_repo, "contract 2")
    assert sdk(sdk_repo, "compat") == 1
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "check"]) == 1
    assert "contract version 1 -> 2" in capsys.readouterr().err
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "tag"]) == 1
    assert git(sdk_repo, "tag", "--list", "sdk-v1.3.0") == ""
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "bump", "major"]) == 0
    commit(sdk_repo, "2.0.0")
    assert sdk(sdk_repo, "compat") == 0
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "check"]) == 0


def test_declared_contract_version_must_match_the_documents(sdk_repo):
    # openapi/partner.json pins Rhover-Contract-Version to "1"; metadata saying "2" is refused.
    path = sdk_repo / "packages/sdk-js/package.json"
    path.write_text(path.read_text().replace('"contractVersion": "1"', '"contractVersion": "2"'))
    assert sdk(sdk_repo, "generate", "--check") == 1
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "check"]) == 1
    assert sdk(sdk_repo, "generate") == 0
    assert declared_contracts(sdk_repo) == ("1", "1")
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "check"]) == 0


# -- the embeddable components ----------------------------------------------

EMBED_FILES = [
    "packages/embed/package.json",
    "packages/embed/src/version.ts",
    "packages/embed/releases",
    "packages/react/package.json",
    "package-lock.json",
    "examples/embed/html/quickstart-snippet.html",
    "docs/embed.md",
]


@pytest.fixture
def embed_repo(tmp_path):
    for rel in EMBED_FILES:
        source, target = REPO / rel, tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copy(source, target)
    version = json.loads((REPO / "packages/embed/package.json").read_text())["version"]
    built = tmp_path / release.EMBED_BUILT
    built.parent.mkdir(parents=True)
    shutil.copy(REPO / f"packages/embed/releases/{version}/rhover.js", built)
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.com")
    git(tmp_path, "config", "commit.gpgsign", "false")
    git(tmp_path, "config", "tag.gpgsign", "false")
    git(tmp_path, "add", "-f", ".")
    git(tmp_path, "commit", "-qm", "init")
    return tmp_path, version


def test_embed_versions_agree_everywhere():
    assert {v for _, v in release.embed_versions(REPO)} == {release.embed_version(REPO)[0]}
    assert len(release.embed_versions(REPO)) == len(release.EMBED_VERSION_FILES)


def test_embed_tag_flow_records_the_integrity_hash(embed_repo, capsys):
    repo, version = embed_repo
    assert release.check_embed(repo) == (f"embed-v{version}", None)
    assert release.main(["--repo", str(repo), "--target", "embed", "tag"]) == 0
    message = git(repo, "tag", "-l", "--format=%(contents)", f"embed-v{version}")
    entry = json.loads((repo / release.EMBED_MANIFEST).read_text())["versions"][version]
    assert f"Integrity: {entry['integrity']}" in message and f"/embed/v{version}/rhover.js" in message
    assert release.main(["--repo", str(repo), "--target", "embed", "tag"]) == 0
    assert "already released" in capsys.readouterr().out


def test_a_released_script_never_changes(embed_repo):
    repo, version = embed_repo
    git(repo, "tag", "-a", f"embed-v{version}", "-m", "x")
    script = repo / f"packages/embed/releases/{version}/rhover.js"
    script.write_bytes(script.read_bytes() + b"\n")
    _, problem = release.check_embed(repo)
    assert problem is not None and "does not match its entry" in problem
    manifest = json.loads((repo / release.EMBED_MANIFEST).read_text())
    manifest["versions"][version].update(release.file_hashes(script.read_bytes()))
    (repo / release.EMBED_MANIFEST).write_text(json.dumps(manifest))
    _, problem = release.check_embed(repo)
    assert problem is not None and "a released script never changes" in problem


def test_an_untagged_version_must_be_what_the_sources_build(embed_repo):
    repo, _ = embed_repo
    built = repo / release.EMBED_BUILT
    built.write_bytes(built.read_bytes() + b"//changed")
    _, problem = release.check_embed(repo)
    assert problem is not None and "no longer build" in problem
    built.unlink()
    _, problem = release.check_embed(repo)
    assert problem is not None and "npm run build" in problem


def test_a_tagged_version_must_still_be_what_the_sources_build(embed_repo):
    repo, version = embed_repo
    git(repo, "tag", "-a", f"embed-v{version}", "-m", "x")
    assert release.check_embed(repo) == (f"embed-v{version}", None)
    built = repo / release.EMBED_BUILT
    built.write_bytes(built.read_bytes() + b"//changed")
    _, problem = release.check_embed(repo)
    assert problem == f"the sources changed since embed-v{version}: bump the version"
    built.unlink()
    _, problem = release.check_embed(repo)
    assert problem is not None and "npm run build" in problem


def test_shown_script_tags_must_name_the_current_version_and_hash(embed_repo):
    repo, version = embed_repo
    doc = repo / "docs/embed.md"
    doc.write_text(doc.read_text().replace(f"v{version}/rhover.js", "v0.0.9/rhover.js", 1))
    _, problem = release.check_embed(repo)
    assert problem is not None and "docs/embed.md shows v0.0.9" in problem
    integrity = json.loads((repo / release.EMBED_MANIFEST).read_text())["versions"][version]["integrity"]
    assert release.sync_embed_snippets(repo, version, integrity) == ["docs/embed.md"]
    assert release.check_embed(repo)[1] is None


def test_embed_version_files_must_agree(embed_repo):
    repo, version = embed_repo
    react = repo / "packages/react/package.json"
    react.write_text(react.read_text().replace(f'"@rhover/embed": "{version}"', '"@rhover/embed": "9.9.9"'))
    _, problem = release.check_embed(repo)
    assert problem is not None and "disagree" in problem
    release.write_embed_version(repo, "0.2.0")
    assert {v for _, v in release.embed_versions(repo)} == {"0.2.0"}
