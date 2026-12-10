"""Documentation examples that CI runs (docs as tests).

Every example is a complete program under ``examples/``, listed in
``examples/examples.toml`` with how to run it. Markdown documents show an
example by placing ``<!-- example: examples/path/file.ext -->`` right above a
fenced code block; that block must equal the file exactly, so the docs can
never show code that CI does not run.

``rc-sdk examples`` checks every embed, then runs each example against the
local mock (``mock.py``) with the environment a developer would set against
the sandbox: ``RHOVER_SECRET_KEY``, ``RHOVER_BASE_URL`` and, for person
examples, ``RHOVER_ACCESS_TOKEN`` and ``RHOVER_CLIENT_ID``. A webhook receiver
example is started, sent one correctly signed delivery (it must answer 2xx),
the same delivery again (2xx, and handled only once) and one tampered delivery
(it must answer 400), then stopped. Its address is open to anyone, so it must
also stay cheap to reach: it answers that signed delivery while another
connection sits idle with its body unsent, and it refuses a body over 64 KiB
(announced, or sent without an announced length) and a malformed length before
reading or verifying anything. A sign-in example (``kind = "oauth-app"``)
is started and walked through as a browser would: ``/connect`` must redirect to
the mock's authorization server, which redirects back to the example's
callback with a code; the callback must answer 2xx (and 400 for a state it did
not issue). A handoff redirect (``kind = "handoff-redirect"``) is started and its
``/start-on-rhover`` must answer each click with 303 to a fresh handoff address
on Rhover's website (the mock's ``/start/hof_...``), never cached.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import shlex
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from . import openapi
from .mock import MockServer

MANIFEST = Path("examples/examples.toml")
EMBED = re.compile(r"<!-- example: (?P<path>[^ ]+) -->\n```[^\n]*\n(?P<code>.*?)```", re.S)
BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


@dataclass(frozen=True)
class Example:
    path: str
    run: list[str]
    kind: str  # script | webhook-receiver | oauth-app | handoff-redirect
    language: str
    expect: str = ""


def load_manifest(repo: Path) -> list[Example]:
    data = tomllib.loads((repo / MANIFEST).read_text())
    out = []
    for entry in data.get("example", []):
        out.append(
            Example(
                path=entry["path"],
                run=list(entry["run"]),
                kind=entry.get("kind", "script"),
                language=entry["language"],
                expect=entry.get("expect", ""),
            )
        )
    return out


def check_embeds(repo: Path, docs: list[Path], examples: list[Example]) -> list[str]:
    """Every embed equals its file; every example appears in some document."""
    problems = []
    shown = set()
    for doc in docs:
        text = doc.read_text()
        for match in EMBED.finditer(text):
            rel = match.group("path")
            shown.add(rel)
            target = repo / rel
            if not target.is_file():
                problems.append(f"{doc.relative_to(repo)}: embeds missing file {rel}")
            elif target.read_text() != match.group("code"):
                problems.append(f"{doc.relative_to(repo)}: the block under {rel} differs from the file")
        if "<!-- example:" in text and len(EMBED.findall(text)) != text.count("<!-- example:"):
            problems.append(f"{doc.relative_to(repo)}: an example marker is not directly above a code block")
    for ex in examples:
        if ex.path not in shown:
            problems.append(f"{ex.path} is in {MANIFEST} but no document shows it")
        if not (repo / ex.path).is_file():
            problems.append(f"{MANIFEST}: {ex.path} does not exist")
    return problems


def example_key(mode: str = "test") -> str:
    return f"rho_{mode}_sk_" + "".join(secrets.choice(BASE62) for _ in range(43))


def sign(secret: str, msg_id: str, timestamp: int, body: bytes) -> str:
    """Sign a delivery with the provisional scheme (as rhover.webhooks._scheme does)."""
    key = base64.b64decode(secret.removeprefix("whsec_"))
    mac = hmac.new(key, f"{msg_id}.{timestamp}.".encode() + body, hashlib.sha256).digest()
    return "v1," + base64.b64encode(mac).decode()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run_examples(repo: Path, only: str | None = None, verbose: bool = False) -> list[str]:
    examples = [e for e in load_manifest(repo) if only is None or e.language == only]
    failures = []
    with MockServer(openapi.load(repo), mode="test") as mock:
        for ex in examples:
            mock.reset()
            env = {
                **os.environ,
                "RHOVER_SECRET_KEY": example_key("test"),
                "RHOVER_BASE_URL": mock.url,
                "RHOVER_ACCESS_TOKEN": "example-person-token",
                "RHOVER_CLIENT_ID": "client_example",
                "NO_COLOR": "1",
            }
            cmd = [part.replace("{path}", ex.path) for part in ex.run]
            started = time.monotonic()
            if ex.kind == "webhook-receiver":
                problem = _run_receiver(repo, cmd, env)
            elif ex.kind == "oauth-app":
                problem = _run_oauth_app(repo, cmd, env, ex.expect)
            elif ex.kind == "handoff-redirect":
                problem = _run_handoff_redirect(repo, cmd, env)
            else:
                problem = _run_script(repo, cmd, env, ex.expect, verbose)
            took = time.monotonic() - started
            status = "ok" if problem is None else "FAIL"
            print(f"{status:4} {ex.path} ({took:.1f}s)")
            if problem:
                failures.append(f"{ex.path}: {problem}")
    return failures


def _run_script(repo: Path, cmd: list[str], env: dict, expect: str, verbose: bool) -> str | None:
    proc = subprocess.run(cmd, cwd=repo, env=env, capture_output=True, text=True, timeout=120)
    if verbose or proc.returncode != 0:
        sys.stdout.write(proc.stdout)
        sys.stderr.write(proc.stderr)
    if proc.returncode != 0:
        return f"exit {proc.returncode} ({shlex.join(cmd)})"
    if expect and expect not in proc.stdout:
        return f"output lacks {expect!r}"
    return None


def _post(url: str, body: bytes, headers: dict) -> int:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 (loopback)
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def _get(url: str, headers: dict | None = None) -> tuple[int, dict[str, str]]:
    """GET without following redirects: the status and the answer's headers."""
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with opener.open(request, timeout=10) as response:
            return response.status, dict(response.headers.items())
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items())


def _start(repo: Path, cmd: list[str], env: dict, port: int) -> tuple[subprocess.Popen, str | None]:
    """Start a server example and wait until it listens on the port."""
    proc = subprocess.Popen(cmd, cwd=repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return proc, f"it exited early ({proc.returncode})"
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return proc, None
        except OSError:
            time.sleep(0.1)
    return proc, "it did not start listening"


def _stop(proc: subprocess.Popen) -> str:
    """Stop a server example; its output."""
    proc.terminate()
    try:
        out, _ = proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, _ = proc.communicate()
    return out or ""


def _run_receiver(repo: Path, cmd: list[str], env: dict) -> str | None:
    port = _free_port()
    secret = "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()
    with tempfile.TemporaryDirectory() as tmp:
        receiver_env = {
            **env,
            "PORT": str(port),
            "RHOVER_WEBHOOK_SECRET": secret,
            "RHOVER_WEBHOOK_DB": str(Path(tmp) / "webhooks.sqlite"),
        }
        proc, problem = _start(repo, cmd, receiver_env, port)
        try:
            if problem:
                return f"the receiver: {problem}"
            # Opened first and left open: a sender that stalls must not keep real deliveries waiting.
            with _open_request(port, b"Content-Length: 1000\r\n"):
                problem = _deliver(f"http://127.0.0.1:{port}/webhooks/rhover", secret)
            problem = problem or _refuses_what_is_no_delivery(port)
        finally:
            out = _stop(proc)
        if problem:
            sys.stdout.write(out)
            return problem
        handled = [line for line in out.splitlines() if line.startswith("event evt_example")]
        if len(handled) != 1:
            sys.stdout.write(out)
            return f"the delivery was handled {len(handled)} times, not once"
        return None


# The largest body a receiver example reads: a delivery holds ids and coarse states only.
RECEIVER_MAX_BODY = 64 * 1024


def _open_request(port: int, headers: bytes) -> socket.socket:
    """Connect and send the head of a webhook POST, with no body."""
    sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    sock.sendall(b"POST /webhooks/rhover HTTP/1.1\r\nHost: 127.0.0.1\r\n" + headers + b"\r\n")
    return sock


def _status(sock: socket.socket, wait: float = 10) -> int | None:
    """The status the receiver answered on this connection, or None when it has not answered within ``wait``."""
    sock.settimeout(wait)
    data = b""
    try:
        while b"\r\n" not in data:
            chunk = sock.recv(1024)
            if not chunk:
                break
            data += chunk
    except OSError:
        return None
    parts = data.split(b" ", 2)
    return int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else None


def _refuses_what_is_no_delivery(port: int) -> str | None:
    """Unsigned requests must cost the receiver nothing: too large or malformed ones are refused unread."""
    with _open_request(port, b"Content-Length: 1000000000\r\n") as huge:
        status = _status(huge)
        if status != 413:
            return f"a request announcing a 1 GB body got {status}, not 413 before any of it was sent"
    with _open_request(port, b"Content-Length: -1\r\n") as negative:
        status = _status(negative)
        if status not in (400, 411):
            return f"a request with a negative Content-Length got {status}, not 400"
    with _open_request(port, b"Transfer-Encoding: chunked\r\n") as unannounced:
        # A body of unannounced length: refused at once, or as soon as it passes the limit.
        status = _status(unannounced, wait=0.5)
        if status is None:
            size = RECEIVER_MAX_BODY + 1
            # Exactly one byte over, so the receiver has read all that was sent when it answers.
            unannounced.sendall(f"{size:x}\r\n".encode() + b"x" * size)
            status = _status(unannounced)
        if status not in (411, 413):
            return f"a body of unannounced length over the limit got {status}, not 411 or 413"
    return None


def _deliver(url: str, secret: str) -> str | None:
    body = json.dumps(
        {"id": "evt_example", "type": "webhook.test", "createdAt": "2026-12-05T12:00:00Z", "data": {}}
    ).encode()
    now = int(time.time())
    headers = {
        "Content-Type": "application/json",
        "webhook-id": "evt_example",
        "webhook-timestamp": str(now),
        "webhook-signature": sign(secret, "evt_example", now, body),
    }
    good = _post(url, body, headers)
    if not 200 <= good < 300:
        return f"a correctly signed delivery got HTTP {good}"
    again = _post(url, body, headers)
    if not 200 <= again < 300:
        return f"the same delivery sent again got HTTP {again}, not 2xx"
    bad = _post(url, body.replace(b"webhook.test", b"webhook.fake"), headers)
    if bad != 400:
        return f"a tampered delivery got HTTP {bad}, not 400"
    return None


def _run_oauth_app(repo: Path, cmd: list[str], env: dict, expect: str) -> str | None:
    port = _free_port()
    app = f"http://127.0.0.1:{port}"
    proc, started = _start(repo, cmd, {**env, "PORT": str(port)}, port)
    try:
        problem = f"the app: {started}" if started else _sign_in(app, env["RHOVER_BASE_URL"])
    finally:
        out = _stop(proc)
    if problem is None and expect and expect not in out:
        problem = f"output lacks {expect!r}"
    if problem:
        sys.stdout.write(out)
    return problem


def _sign_in(app: str, rhover: str) -> str | None:
    """Walk through the sign-in as the person's browser does."""
    status, headers = _get(f"{app}/connect")
    authorize = headers.get("Location", "")
    if status != 302 or not authorize.startswith(f"{rhover}/oauth/authorize?"):
        return f"/connect answered HTTP {status}, not a redirect to Rhover's sign-in ({authorize!r})"
    cookie = headers.get("Set-Cookie", "").split(";")[0]
    status, headers = _get(authorize)
    callback = headers.get("Location", "")
    if status != 302 or not callback.startswith(f"{app}/callback?"):
        return f"the authorization server answered HTTP {status}, not a redirect to the app ({callback!r})"
    forged = f"{app}/callback?" + urlsplit(callback).query.replace("state=", "state=forged")
    status, _ = _get(forged, {"Cookie": cookie} if cookie else {})
    if status != 400:
        return f"a callback with a state the app did not issue got HTTP {status}, not 400"
    status, headers = _get(f"{app}/connect")
    cookie = headers.get("Set-Cookie", "").split(";")[0]
    status, headers = _get(headers.get("Location", ""))
    status, _ = _get(headers.get("Location", ""), {"Cookie": cookie} if cookie else {})
    if not 200 <= status < 300:
        return f"the callback answered HTTP {status}"
    return None


def _run_handoff_redirect(repo: Path, cmd: list[str], env: dict) -> str | None:
    port = _free_port()
    proc, started = _start(repo, cmd, {**env, "PORT": str(port)}, port)
    try:
        problem = f"the app: {started}" if started else _click_twice(f"http://127.0.0.1:{port}", env["RHOVER_BASE_URL"])
    finally:
        out = _stop(proc)
    if problem:
        sys.stdout.write(out)
    return problem


def _click_twice(app: str, rhover: str) -> str | None:
    """Each click must get its own handoff: 303 to Rhover's start page, not cacheable."""
    seen = []
    for _ in range(2):
        status, headers = _get(f"{app}/start-on-rhover")
        location = headers.get("Location", "")
        if status != 303 or not re.fullmatch(re.escape(rhover) + r"/start/hof_[0-9A-Za-z]{43}", location):
            return f"/start-on-rhover answered HTTP {status}, not 303 to a handoff ({location!r})"
        if "no-store" not in headers.get("Cache-Control", ""):
            return "the redirect may be cached: a handoff works once, so send Cache-Control: no-store"
        seen.append(location)
    if seen[0] == seen[1]:
        return "two clicks got the same handoff"
    status, _ = _get(f"{app}/elsewhere")
    return None if status == 404 else f"/elsewhere answered HTTP {status}, not 404"
