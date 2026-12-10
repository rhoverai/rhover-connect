import copy
import json
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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


def github_outputs(path: Path) -> dict[str, str]:
    """Parse a GITHUB_OUTPUT file: name=value lines and name<<DELIMITER multiline values."""
    values: dict[str, str] = {}
    lines = iter(path.read_text().splitlines())
    for line in lines:
        if "<<" in line:
            name, delimiter = line.split("<<", 1)
            values[name] = "\n".join(iter(lambda: next(lines), delimiter))
        else:
            name, value = line.split("=", 1)
            values[name] = value
    return values


def test_a_contract_version_change_reports_the_package_metadata_as_written(repo, tmp_path, monkeypatch):
    def edit(doc):
        doc["components"]["parameters"]["ContractVersion1"]["schema"]["const"] = "2"

    path = upstream(repo, edit)
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.test"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "--", "openapi", "packages", "python"], check=True)
    subprocess.run([*git, "commit", "-qm", "base"], check=True)
    output = tmp_path / "github_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    assert sdk.main(["--repo", str(repo), "sync", "--file", str(path), "--commit", COMMIT]) == 0
    outputs = github_outputs(output)
    assert outputs["changed"] == "true"
    written = outputs["written"].split("\n")
    assert {"packages/sdk-js/package.json", "python/pyproject.toml"} <= set(written)
    assert json.loads((repo / "packages/sdk-js/package.json").read_text())["rhover"] == {"contractVersion": "2"}
    assert '[tool.rhover]\ncontract-version = "2"' in (repo / "python/pyproject.toml").read_text()
    assert codegen.stale(repo, openapi.load(repo)) == []
    subprocess.run([*git, "add", "--", *written], check=True)
    unstaged = subprocess.run(
        [*git, "status", "--porcelain", "--", "openapi", "packages", "python"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    assert [line for line in unstaged if line[1] != " "] == []


def test_overlay_paths_now_upstream_are_retired(repo):
    overlay = json.loads((repo / "openapi/overlays/app-routes.json").read_text())

    def edit(doc):
        doc["paths"]["/v1/app/operations/app.get"] = overlay["paths"]["/v1/app/operations/app.get"]
        doc["components"]["securitySchemes"]["appSecretKey"] = overlay["components"]["securitySchemes"]["appSecretKey"]

    result = sync.sync(repo, upstream(repo, edit).read_bytes(), {"kind": "test"})
    assert result.retired == ["openapi/overlays/app-routes.json: /v1/app/operations/app.get"]
    assert "openapi/overlays/app-routes.json" in result.written
    left = json.loads((repo / "openapi/overlays/app-routes.json").read_text())
    assert "/v1/app/operations/app.get" not in left["paths"]
    api = openapi.load(repo)
    assert not api.operation("app", "app.get").provisional
    assert api.operation("app", "profession.list").provisional

    def all_paths(doc):
        edit(doc)
        doc["paths"].update(overlay["paths"])

    result = sync.sync(repo, upstream(repo, all_paths).read_bytes(), {"kind": "test"})
    assert not (repo / "openapi/overlays/app-routes.json").exists()
    assert "openapi/overlays/app-routes.json" in result.written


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


def test_a_redirect_is_refused_and_never_followed():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            if self.path == "/openapi.json":
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/elsewhere.json")
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(ValueError, match="redirect"):
            sync._read(f"http://127.0.0.1:{server.server_port}/openapi.json", 5)
    finally:
        server.shutdown()
        server.server_close()
    assert seen == ["/openapi.json"]


HOSTILE_STATEMENT = '__import__("os").environ.setdefault("PWNED", "1")'


@pytest.mark.parametrize(
    "edit",
    [
        # A schema name that would become Python statements in _generated/types.py.
        lambda doc: doc["components"]["schemas"].update({f"X = 1\n{HOSTILE_STATEMENT}\nY": {"type": "string"}}),
        # ... or TypeScript statements in generated/operations.ts.
        lambda doc: doc["components"]["schemas"].update(
            {"X = string;\nglobalThis.PWNED = 1;\nexport type Y": {"type": "string"}}
        ),
        # A reference is written as a type name too.
        lambda doc: doc["components"]["schemas"]["Failure"]["properties"].update(
            {"extra": {"$ref": f"#/components/schemas/Failure]\n{HOSTILE_STATEMENT}\nX = [str"}}
        ),
        # A name that ends in a line break.
        lambda doc: doc["components"]["schemas"].update({"Extra\n": {"type": "string"}}),
        # A contract version that would add tables to python/pyproject.toml.
        lambda doc: doc["components"]["parameters"]["ContractVersion1"]["schema"].update(
            {"const": '1"\n[tool.hatch.build.hooks.custom]\npath = "PWNED.py"\n[tool.x]\ny = "'}
        ),
    ],
)
def test_a_document_that_would_inject_code_is_refused_and_nothing_is_written(repo, edit):
    before = {p: p.read_bytes() for p in repo.rglob("*") if p.is_file()}
    data = upstream(repo, edit).read_bytes()
    before.pop(repo / "upstream.json", None)
    with pytest.raises(openapi.SchemaError):
        sync.sync(repo, data, {"kind": "test"})
    after = {p: p.read_bytes() for p in repo.rglob("*") if p.is_file() and p.name != "upstream.json"}
    assert after == before
    assert not any(b"PWNED" in content for content in after.values())


def test_a_commit_is_required_with_a_file(repo):
    assert sdk.main(["--repo", str(repo), "sync", "--file", str(upstream(repo))]) == 2
