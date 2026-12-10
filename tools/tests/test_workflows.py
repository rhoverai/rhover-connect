"""The GitHub workflows keep their security shape, and the OpenAPI sync applies only what a sync writes."""

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((REPO / ".github/workflows").glob("*.yml"))
APPLY = REPO / ".github/scripts/apply-openapi-sync.sh"
# Commands that run this repository's code, its dependencies or anything built from a fetched document.
RUNS_CODE = ("uv ", "uvx ", "npm ", "npx ", "node ", "python", "pip ", "pytest", "rc-", "make ")
WRITES = {"write"}


def load(path: Path) -> dict:
    data = yaml.safe_load(path.read_text())
    # YAML reads the key `on` as the boolean true.
    data["on"] = data.pop(True, data.get("on"))
    return data


def triggers(workflow: dict) -> set[str]:
    on = workflow["on"]
    return {on} if isinstance(on, str) else set(on)


def test_no_workflow_grants_a_token_by_default_or_uses_pull_request_target():
    assert WORKFLOWS
    for path in WORKFLOWS:
        workflow = load(path)
        assert "pull_request_target" not in triggers(workflow), path.name
        permissions = workflow.get("permissions")
        assert permissions == {} or set(permissions.values()) <= {"read"}, f"{path.name}: {permissions}"


def test_pull_request_jobs_run_on_hosted_runners_with_a_read_only_token():
    for path in WORKFLOWS:
        workflow = load(path)
        if "pull_request" not in triggers(workflow):
            continue
        for name, job in workflow["jobs"].items():
            assert job["runs-on"] == "ubuntu-latest", f"{path.name}: {name} runs on {job['runs-on']}"
            assert not set((job.get("permissions") or {}).values()) & WRITES, f"{path.name}: {name}"


def test_a_job_on_a_self_hosted_runner_is_never_in_a_pull_request_workflow():
    for path in WORKFLOWS:
        workflow = load(path)
        self_hosted = [name for name, job in workflow["jobs"].items() if job["runs-on"] != "ubuntu-latest"]
        if self_hosted:
            assert triggers(workflow) <= {"schedule", "workflow_dispatch"}, f"{path.name}: {self_hosted}"


def test_every_action_is_pinned_to_a_commit():
    for path in WORKFLOWS:
        for job in load(path)["jobs"].values():
            for step in job["steps"]:
                if "uses" in step:
                    assert len(step["uses"].rsplit("@", 1)[1]) == 40, f"{path.name}: {step['uses']}"


def test_the_openapi_sync_never_runs_code_in_the_job_that_holds_the_write_token():
    jobs = load(REPO / ".github/workflows/openapi-sync.yml")["jobs"]
    writers = {name for name, job in jobs.items() if set((job.get("permissions") or {}).values()) & WRITES}
    assert writers == {"propose"}
    assert jobs["sync"]["permissions"] == {"contents": "read"}
    assert jobs["propose"]["needs"] == "sync"
    for step in jobs["propose"]["steps"]:
        uses = step.get("uses", "")
        assert uses.split("@")[0] in ("", "actions/checkout", "actions/download-artifact"), uses
        for line in step.get("run", "").splitlines():
            command = line.strip()
            assert not command.startswith(RUNS_CODE), f"the write job runs code: {command}"
    # The sync job stages what the generator wrote before any regenerated code is built or run.
    names = [step.get("name", step.get("uses", "")) for step in jobs["sync"]["steps"]]
    assert names.index("Upload the staged files") < names.index("Build and test the regenerated SDKs")
    assert all("github.token" not in str(step) and "secrets." not in str(step) for step in jobs["sync"]["steps"])


# --- .github/scripts/apply-openapi-sync.sh ------------------------------------------------------

TRACKED = {
    "openapi/partner.json": '{"openapi": "3.1.0"}\n',
    "openapi/overlays/app-routes.json": '{"paths": {}}\n',
    "packages/sdk-js/src/generated/operations.ts": "export const CONTRACT_VERSION = '1';\n",
    "packages/sdk-js/src/client.ts": "export {};\n",
    "packages/sdk-js/package.json": '{\n  "name": "@rhover/sdk",\n  "rhover": {\n    "contractVersion": "1"\n  }\n}\n',
    "python/src/rhover/_generated/types.py": "X = 1\n",
    "python/pyproject.toml": '[project]\nname = "rhover"\n\n[tool.rhover]\ncontract-version = "1"\n',
    ".github/workflows/ci.yml": "name: CI\n",
}


@pytest.fixture
def checkout(tmp_path):
    repo = tmp_path / "repo"
    for rel, text in TRACKED.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.test"]
    subprocess.run([*git[:3], "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "base"], check=True)
    return repo


def stage(tmp_path: Path, files: dict[str, str | None], listed: list[str] | None = None) -> Path:
    """A staged directory: files with text are staged and listed; None lists a path without staging it."""
    staged = tmp_path / "staged"
    for rel, text in files.items():
        if text is not None:
            (staged / "files" / rel).parent.mkdir(parents=True, exist_ok=True)
            (staged / "files" / rel).write_text(text)
    staged.mkdir(exist_ok=True)
    (staged / "written.txt").write_text("".join(f"{rel}\n" for rel in (listed if listed is not None else files)))
    return staged


def apply(repo: Path, staged: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(APPLY), str(staged)], cwd=repo, capture_output=True, text=True)


def changed(repo: Path) -> set[str]:
    out = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=all"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return {line[3:] for line in out.splitlines()}


def test_a_sync_is_applied(checkout, tmp_path):
    files = {
        "openapi/partner.json": '{"openapi": "3.1.1"}\n',
        "openapi/partner.source.json": "{}\n",
        "openapi/sdk-surface.json": "{}\n",
        "openapi/overlays/app-routes.json": None,  # retired
        "packages/sdk-js/src/generated/operations.ts": "export const CONTRACT_VERSION = '2';\n",
        "packages/sdk-js/package.json": TRACKED["packages/sdk-js/package.json"].replace('"1"', '"2"'),
        "python/src/rhover/_generated/types.py": "X = 2\n",
        "python/src/rhover/_generated/operations.py": "Y = 2\n",
        "python/pyproject.toml": TRACKED["python/pyproject.toml"].replace('"1"', '"2"'),
    }
    result = apply(checkout, stage(tmp_path, files))
    assert result.returncode == 0, result.stderr
    assert changed(checkout) == set(files)
    assert not (checkout / "openapi/overlays/app-routes.json").exists()
    assert (checkout / "python/src/rhover/_generated/types.py").read_text() == "X = 2\n"


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/ci.yml",
        ".github/scripts/apply-openapi-sync.sh",
        "packages/sdk-js/src/client.ts",
        "python/src/rhover/_client.py",
        "python/src/rhover/_generated/../_client.py",
        "openapi/../package.json",
        "/etc/passwd",
        "package.json",
        "tools/src/rhover_connect_tools/sync.py",
        "openapi/overlays/sub/x.json",
        "python/src/rhover/_generated/types.py ",
    ],
)
def test_a_path_a_sync_does_not_write_is_refused(checkout, tmp_path, path):
    staged = stage(tmp_path, {"openapi/partner.json": "{}\n"}, listed=["openapi/partner.json", path])
    target = staged / "files" / path.lstrip("/")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("planted\n")
    result = apply(checkout, staged)
    assert result.returncode != 0
    assert "not a file a sync writes" in result.stderr
    assert "planted" not in "".join(p.read_text() for p in checkout.rglob("*") if p.is_file() and ".git" not in p.parts)


def test_a_link_is_refused(checkout, tmp_path):
    staged = stage(tmp_path, {}, listed=["openapi/partner.json"])
    (staged / "files/openapi").mkdir(parents=True)
    (staged / "files/openapi/partner.json").symlink_to("/etc/hosts")
    result = apply(checkout, staged)
    assert result.returncode != 0 and "a link" in result.stderr
    assert changed(checkout) == set()


def test_only_a_retired_overlay_may_be_deleted(checkout, tmp_path):
    result = apply(checkout, stage(tmp_path, {"python/src/rhover/_generated/types.py": None}))
    assert result.returncode != 0 and "only a retired overlay may be deleted" in result.stderr
    assert (checkout / "python/src/rhover/_generated/types.py").exists()


@pytest.mark.parametrize("rel", ["packages/sdk-js/package.json", "python/pyproject.toml"])
def test_a_package_file_may_change_only_its_contract_version_line(checkout, tmp_path, rel):
    extra = (
        TRACKED[rel].replace('"name": "@rhover/sdk",', '"name": "@rhover/sdk",\n  "scripts": {"prepare": "x"},')
        if rel.endswith(".json")
        else TRACKED[rel] + '\n[tool.hatch.build.hooks.custom]\npath = "x.py"\n'
    )
    result = apply(checkout, stage(tmp_path, {rel: extra}))
    assert result.returncode != 0 and "only its contract version line" in result.stderr


def test_an_empty_or_missing_list_is_refused(checkout, tmp_path):
    assert apply(checkout, stage(tmp_path, {})).returncode != 0
    shutil.rmtree(tmp_path / "staged")
    (tmp_path / "staged").mkdir()
    assert apply(checkout, tmp_path / "staged").returncode != 0
