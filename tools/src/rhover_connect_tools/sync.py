"""Keep the vendored partner OpenAPI document in step with Rhover's published one.

``openapi/partner.json`` is a pinned copy; ``openapi/partner.source.json``
records where it came from and its SHA-256. A sync reads the upstream
document (Rhover's published URL, or a file from a checkout of Rhover's API
repository with its commit), and when it differs from the vendored copy
writes it, records the new source, retires overlay paths the document now
describes and regenerates the SDK surface. It never touches anything else,
and ``Result.written`` lists every file it changed or deleted.
"""

from __future__ import annotations

import hashlib
import json
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from . import codegen, openapi

MAX_BYTES = 8 * 1024 * 1024
DOCUMENT = Path("openapi/partner.json")
SOURCE = Path("openapi/partner.source.json")


@dataclass
class Result:
    changed: bool
    sha256: str
    source: dict
    retired: list[str] = field(default_factory=list)
    written: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "changed": self.changed,
            "sha256": self.sha256,
            "source": self.source,
            "retiredOverlayPaths": self.retired,
            "written": self.written,
        }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect: the document is read from the address given and nowhere else."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]  # noqa: ANN001, ANN201
        raise ValueError(f"the upstream document URL answered a redirect (HTTP {code}); give its final address")


def fetch(url: str, timeout: float = 30) -> bytes:
    if not url.startswith("https://"):
        raise ValueError("the upstream document URL must be https")
    return _read(url, timeout)


def _read(url: str, timeout: float) -> bytes:
    """The body at ``url``, at most ``MAX_BYTES``, following no redirect (one could lead to plain http)."""
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "rhover-connect-sync"})
    opener = urllib.request.build_opener(_NoRedirect)
    with opener.open(request, timeout=timeout) as response:  # noqa: S310 (fetch allows https only)
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError(f"the upstream document is larger than {MAX_BYTES} bytes")
    return data


def check_document(data: bytes) -> dict:
    """Parse and sanity-check an upstream document; the SDK model must build from it."""
    document = json.loads(data)
    if not isinstance(document, dict) or not str(document.get("openapi", "")).startswith("3.1"):
        raise ValueError("not an OpenAPI 3.1 document")
    if document.get("info", {}).get("title") != "Rhover partner API":
        raise ValueError(f"unexpected document title {document.get('info', {}).get('title')!r}")
    openapi.build(document)
    return document


def retire_overlays(repo: Path, document: dict) -> tuple[list[str], list[str]]:
    """Remove overlay paths the upstream document now describes; delete emptied overlays.

    Returns the retired ``overlay: path`` entries and the overlay files changed or deleted.
    """
    retired = []
    touched = []
    for path in sorted((repo / "openapi" / "overlays").glob("*.json")):
        overlay = json.loads(path.read_text())
        paths = overlay.get("paths", {})
        dropped = [p for p in paths if p in document.get("paths", {})]
        if not dropped:
            continue
        rel = path.relative_to(repo).as_posix()
        retired += [f"{rel}: {p}" for p in dropped]
        touched.append(rel)
        for p in dropped:
            del paths[p]
        if paths:
            path.write_text(json.dumps(overlay, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
        else:
            path.unlink()
    return retired, touched


def sync(repo: Path, data: bytes, source: dict, *, write: bool = True) -> Result:
    document = check_document(data)
    sha = hashlib.sha256(data).hexdigest()
    current = json.loads((repo / DOCUMENT).read_text())
    record = json.loads((repo / SOURCE).read_text())
    changed = document != current
    if not changed or not write:
        return Result(changed, sha, record["source"])
    (repo / DOCUMENT).write_bytes(data)
    record.update(
        {
            "source": source,
            "sha256": sha,
            "vendoredAt": datetime.now(UTC).strftime("%Y-%m-%d"),
            "contract": str(
                document["components"]["parameters"]["ContractVersion1"]["schema"].get("const", record["contract"])
            ),
        }
    )
    (repo / SOURCE).write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    retired, overlays = retire_overlays(repo, document)
    generated = [p.as_posix() for p in codegen.write(repo, openapi.load(repo))]
    return Result(True, sha, source, retired, [DOCUMENT.as_posix(), SOURCE.as_posix(), *overlays, *generated])
