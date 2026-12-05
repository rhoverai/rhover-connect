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
