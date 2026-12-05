import copy
import json
import shutil
from pathlib import Path

import pytest
from rhover_connect_tools import codegen, openapi, sdk, sync

REPO = Path(__file__).resolve().parents[2]
COMMIT = "a" * 40


@pytest.fixture
def repo(tmp_path):
    for rel in ("openapi", "packages/sdk-js/src/generated", "python/src/rhover/_generated"):
        shutil.copytree(REPO / rel, tmp_path / rel)
    for rel in ("packages/sdk-js/package.json", "python/pyproject.toml"):
        shutil.copy(REPO / rel, tmp_path / rel)
    return tmp_path


def upstream(repo: Path, edit=None) -> Path:
    doc = json.loads((repo / "openapi/partner.json").read_text())
    if edit:
        edit(doc)
    path = repo / "upstream.json"
    path.write_text(json.dumps(doc, indent=2) + "\n")
    return path


def test_an_identical_document_changes_nothing(repo, capsys):
    before = (repo / "openapi/partner.source.json").read_text()
    path = upstream(repo)
    assert sdk.main(["--repo", str(repo), "sync", "--file", str(path), "--commit", COMMIT]) == 0
    assert json.loads(capsys.readouterr().out)["changed"] is False
    assert (repo / "openapi/partner.source.json").read_text() == before


def test_a_new_document_is_vendored_recorded_and_generated(repo):
    def edit(doc):
        doc["paths"]["/v1/agent/operations/request.own.count"] = copy.deepcopy(
            doc["paths"]["/v1/agent/operations/request.own.get"]
        )

    path = upstream(repo, edit)
    assert sdk.main(["--repo", str(repo), "sync", "--file", str(path), "--commit", COMMIT, "--check"]) == 1
    assert sdk.main(["--repo", str(repo), "sync", "--file", str(path), "--commit", COMMIT]) == 0
    assert (repo / "openapi/partner.json").read_bytes() == path.read_bytes()
    record = json.loads((repo / "openapi/partner.source.json").read_text())
    assert record["source"]["commit"] == COMMIT
    assert record["sha256"] == sync.hashlib.sha256(path.read_bytes()).hexdigest()
    assert "request.own.count" in (repo / codegen.TS_OUT).read_text()
    assert codegen.stale(repo, openapi.load(repo)) == []


def test_overlay_paths_now_upstream_are_retired(repo):
    overlay = json.loads((repo / "openapi/overlays/app-routes.json").read_text())

    def edit(doc):
        doc["paths"]["/v1/app/operations/app.get"] = overlay["paths"]["/v1/app/operations/app.get"]
        doc["components"]["securitySchemes"]["appSecretKey"] = overlay["components"]["securitySchemes"]["appSecretKey"]

    result = sync.sync(repo, upstream(repo, edit).read_bytes(), {"kind": "test"})
    assert result.retired == ["openapi/overlays/app-routes.json: /v1/app/operations/app.get"]
    left = json.loads((repo / "openapi/overlays/app-routes.json").read_text())
    assert "/v1/app/operations/app.get" not in left["paths"]
    api = openapi.load(repo)
    assert not api.operation("app", "app.get").provisional
    assert api.operation("app", "profession.list").provisional

    def all_paths(doc):
        edit(doc)
        doc["paths"].update(overlay["paths"])

    sync.sync(repo, upstream(repo, all_paths).read_bytes(), {"kind": "test"})
    assert not (repo / "openapi/overlays/app-routes.json").exists()


@pytest.mark.parametrize(
    "data",
    [b"not json", b'{"openapi": "3.0.3", "info": {"title": "Rhover partner API"}}', b'{"openapi": "3.1.0"}'],
)
def test_bad_documents_are_refused(repo, data):
    with pytest.raises(ValueError):
        sync.sync(repo, data, {"kind": "test"})


def test_a_document_the_generator_cannot_read_is_refused(repo):
    def edit(doc):
        schema = doc["paths"]["/v1/agent/operations/profession.list"]["post"]["requestBody"]["content"]
        schema["application/json"]["schema"]["patternProperties"] = {}

    with pytest.raises(openapi.SchemaError):
        sync.sync(repo, upstream(repo, edit).read_bytes(), {"kind": "test"})


def test_only_https_urls_are_fetched():
    with pytest.raises(ValueError, match="https"):
        sync.fetch("http://example.test/openapi.json")


def test_a_commit_is_required_with_a_file(repo):
    assert sdk.main(["--repo", str(repo), "sync", "--file", str(upstream(repo))]) == 2
