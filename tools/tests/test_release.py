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


@pytest.fixture
def sdk_repo(repo):
    for rel in ("openapi", "packages/sdk-js/src", "python/src"):
        shutil.copytree(REPO / rel, repo / rel)
    for rel in ("packages/sdk-js/package.json", "python/pyproject.toml", "package-lock.json", "uv.lock"):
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
    assert lock["packages"]["packages/sdk-js"]["version"] == after.pop()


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


def test_sdk_major_must_equal_the_contract_version_from_1_0_0(sdk_repo, capsys):
    # The committed contract version is 1: 0.x is pre-release, 1.x matches, 2.x does not.
    assert json.loads((sdk_repo / "openapi/sdk-surface.json").read_text())["contractVersion"] == "1"
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "check"]) == 0
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "bump", "2.0.0"]) == 0
    commit(sdk_repo, "two")
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "check"]) == 1
    assert "must have major version 1" in capsys.readouterr().err
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "tag"]) == 1
    assert git(sdk_repo, "tag", "--list", "sdk-v*") == ""
    release.write_sdk_version(sdk_repo, "1.0.0")
    commit(sdk_repo, "one")
    assert release.main(["--repo", str(sdk_repo), "--target", "sdk", "check"]) == 0
