"""The fixture recorder against a local server that holds it to the protocol's request headers."""

import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from rhover_evals import FIXTURES, cli

PROTOCOL = "2026-07-28"
# What the server returns, with object keys deliberately out of alphabetical order and the tools in an
# order of their own: the recorder must sort the first and keep the second.
TOOLS = [
    {
        "name": "request.own.list",
        "title": "List",
        "inputSchema": {"type": "object", "properties": {}},
        "description": "d",
    },
    {
        "title": "Guide",
        "name": "introduction.guide",
        "description": "g",
        "annotations": {"readOnlyHint": True, "title": "Guide"},
    },
]
GUIDE = {"guide": ["one", "two"], "disclosure": {"version": "v", "points": ["p"], "title": "t"}}


def reordered(value):
    """The same content with every object's keys in the opposite order."""
    if isinstance(value, dict):
        return {key: reordered(value[key]) for key in reversed(list(value))}
    if isinstance(value, list):
        return [reordered(item) for item in value]
    return value


def serve(seen, tools=TOOLS, guide=GUIDE):
    """A server with Rhover's header rule for this protocol: Mcp-Method names the body's method, and a tool call
    also names its tool in Mcp-Name; a call without it is refused with HTTP 400 and code -32020."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            method, params = message["method"], message.get("params", {})
            seen.append((method, {key.lower(): value for key, value in self.headers.items()}))
            named = self.headers.get("Mcp-Name")
            if self.headers.get("Mcp-Method") != method or (method == "tools/call" and named != params.get("name")):
                return self.answer(
                    400, {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32020, "message": "Bad Request"}}
                )
            if method == "server/discover":
                result = {"supportedVersions": [PROTOCOL], "instructions": "Rhover helps a person hire a lawyer."}
            elif method == "tools/list":
                result = {"tools": tools}
            else:
                result = {"structuredContent": guide, "content": [{"type": "text", "text": "guide"}]}
            self.answer(200, {"result": result, "jsonrpc": "2.0", "id": message["id"]})

        def answer(self, status, payload):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/mcp/directory"


def record(tmp_path, monkeypatch, **served):
    seen = []
    server, url = serve(seen, **served)
    monkeypatch.setattr(cli, "FIXTURES", tmp_path)
    monkeypatch.setenv(cli.LIVE_ENV, "1")  # the deliberate opt-in; the URL is this loopback server
    try:
        code = cli.main(["record-tools", "--url", url])
    finally:
        server.shutdown()
    return code, seen


def test_a_tool_call_names_its_tool_in_a_header_and_the_other_calls_do_not(tmp_path, monkeypatch):
    code, seen = record(tmp_path, monkeypatch)
    assert code == 0
    assert [method for method, _ in seen] == ["server/discover", "tools/list", "tools/call"]
    for method, headers in seen:
        assert headers["mcp-protocol-version"] == PROTOCOL and headers["mcp-method"] == method
        assert "authorization" not in headers  # recorded without sign-in
    discover, listing, call = (headers for _, headers in seen)
    assert "mcp-name" not in discover and "mcp-name" not in listing
    assert call["mcp-name"] == "introduction.guide"
    recorded = json.loads((tmp_path / "tools.json").read_text())
    assert recorded["anonymousTools"] == ["request.own.list", "introduction.guide"]
    assert json.loads((tmp_path / "guide.json").read_text())["result"] == GUIDE


def test_the_test_server_refuses_a_tool_call_without_the_header():
    seen = []
    server, url = serve(seen)
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "introduction.guide"}}
    ).encode()
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json", "Mcp-Method": "tools/call"}
    )
    try:
        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(request, timeout=10)  # noqa: S310 (loopback test server)
    finally:
        server.shutdown()
    assert refused.value.code == 400


def test_a_recording_does_not_depend_on_the_servers_key_order(tmp_path, monkeypatch):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    assert record(first, monkeypatch)[0] == 0
    assert record(second, monkeypatch, tools=reordered(TOOLS), guide=reordered(GUIDE))[0] == 0
    for name in ("tools.json", "guide.json"):
        assert (first / name).read_bytes() == (second / name).read_bytes(), name
    written = json.loads((first / "tools.json").read_text())
    # The fixture's own fields keep their order, the tools keep the server's order, and every object the
    # server returned has sorted keys.
    assert list(written) == ["recorded", "source", "protocolVersion", "instructions", "anonymousTools", "tools"]
    assert [tool["name"] for tool in written["tools"]] == ["request.own.list", "introduction.guide"]
    assert all(list(tool) == sorted(tool) for tool in written["tools"])
    assert list(written["tools"][1]["annotations"]) == ["readOnlyHint", "title"]
    guide = json.loads((first / "guide.json").read_text())
    assert list(guide) == ["recorded", "source", "result"] and list(guide["result"]["disclosure"]) == [
        "points",
        "title",
        "version",
    ]


def test_the_tracked_fixtures_are_already_in_the_recorders_style(tmp_path, monkeypatch):
    # The fixtures in the repository are the recorder's own output: writing their content again changes no byte.
    monkeypatch.setattr(cli, "FIXTURES", tmp_path)
    for name in ("tools.json", "guide.json"):
        tracked = (FIXTURES / name).read_text()
        cli._write_fixture(name, json.loads(tracked))
        assert (tmp_path / name).read_text() == tracked, name
