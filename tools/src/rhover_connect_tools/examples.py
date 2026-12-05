"""Documentation examples that CI runs (docs as tests).

Every example is a complete program under ``examples/``, listed in
``examples/examples.toml`` with how to run it. Markdown documents show an
example by placing ``<!-- example: examples/path/file.ext -->`` right above a
fenced code block; that block must equal the file exactly, so the docs can
never show code that CI does not run.

``rc-sdk examples`` checks every embed, then runs each example against the
local mock (``mock.py``) with the environment a developer would set against
the sandbox: ``RHOVER_SECRET_KEY``, ``RHOVER_BASE_URL`` and, for person
examples, ``RHOVER_ACCESS_TOKEN``. A webhook receiver example is started, sent
one correctly signed delivery (it must answer 2xx) and one tampered delivery
(it must answer 400), then stopped.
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
import time
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import openapi
from .mock import MockServer

MANIFEST = Path("examples/examples.toml")
EMBED = re.compile(r"<!-- example: (?P<path>[^ ]+) -->\n```[^\n]*\n(?P<code>.*?)```", re.S)
BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


@dataclass(frozen=True)
class Example:
    path: str
    run: list[str]
    kind: str  # script | webhook-receiver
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
                "NO_COLOR": "1",
            }
            cmd = [part.replace("{path}", ex.path) for part in ex.run]
            started = time.monotonic()
            if ex.kind == "webhook-receiver":
                problem = _run_receiver(repo, cmd, env)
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


def _run_receiver(repo: Path, cmd: list[str], env: dict) -> str | None:
    port = _free_port()
    secret = "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()
    proc = subprocess.Popen(
        cmd,
        cwd=repo,
        env={**env, "PORT": str(port), "RHOVER_WEBHOOK_SECRET": secret},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    url = f"http://127.0.0.1:{port}/webhooks/rhover"
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return f"the receiver exited early ({proc.returncode})"
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            return "the receiver did not start listening"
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
        bad = _post(url, body.replace(b"webhook.test", b"webhook.fake"), headers)
        if bad != 400:
            return f"a tampered delivery got HTTP {bad}, not 400"
        return None
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
