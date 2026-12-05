"""Backward compatibility of the SDKs' public surface between two versions.

The surface (``openapi/sdk-surface.json``, written by the generator) lists
every operation of both clients and flattens each input and output type into
``path -> {kind, required, nullable, values}``. Comparing two surfaces finds
what would break code written against the older SDK:

- an operation removed or moved;
- input: a new required field, a field removed, a type changed, an optional
  field made required, a literal value removed;
- output: a field removed, a type changed, a required field made optional or
  nullable, an operation that is no longer safe to retry.

Additions (new operations, optional inputs, output fields, literal values in
inputs) are compatible. New literal values in outputs are reported as notes:
code that switches over every value should handle them.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Change:
    operation: str
    path: str
    what: str
    breaking: bool

    def __str__(self) -> str:
        tag = "BREAKING" if self.breaking else "note"
        where = f"{self.operation} {self.path}".strip()
        return f"[{tag}] {where}: {self.what}"


def compare(old: dict, new: dict) -> list[Change]:
    changes: list[Change] = []
    if old.get("contractVersion") != new.get("contractVersion"):
        changes.append(
            Change("", "", f"contract version {old.get('contractVersion')} -> {new.get('contractVersion')}", True)
        )
    for code in sorted(set(old.get("failureCodes", [])) - set(new.get("failureCodes", []))):
        changes.append(Change("", "failure codes", f"{code!r} no longer documented", False))
    for code in sorted(set(new.get("failureCodes", [])) - set(old.get("failureCodes", []))):
        changes.append(Change("", "failure codes", f"new code {code!r}", False))
    old_ops, new_ops = old.get("operations", {}), new.get("operations", {})
    for key in sorted(set(old_ops) - set(new_ops)):
        changes.append(Change(key, "", "operation removed", True))
    for key in sorted(set(new_ops) - set(old_ops)):
        changes.append(Change(key, "", "operation added", False))
    for key in sorted(set(old_ops) & set(new_ops)):
        changes += _compare_operation(key, old_ops[key], new_ops[key])
    return changes


def _compare_operation(key: str, old: dict, new: dict) -> list[Change]:
    out = []
    if old["path"] != new["path"]:
        out.append(Change(key, "", f"route moved {old['path']} -> {new['path']}", True))
    if old["typePrefix"] != new["typePrefix"]:
        out.append(Change(key, "", f"type names {old['typePrefix']}* -> {new['typePrefix']}*", True))
    if old["idempotent"] and not new["idempotent"]:
        out.append(Change(key, "", "no longer safe to repeat: the SDK stops retrying lost answers", True))
    if old["paginated"] and not new["paginated"]:
        out.append(Change(key, "", "no longer cursor-paginated", True))
    if old["mutation"] != new["mutation"]:
        out.append(Change(key, "", f"mutation {old['mutation']} -> {new['mutation']}", False))
    if old["provisional"] and not new["provisional"]:
        out.append(Change(key, "", "now described by Rhover's published document (overlay entry retired)", False))
    of, nf = old["fields"], new["fields"]
    for path in sorted(set(of) | set(nf)):
        side = "input" if path.startswith("input") else "output"
        out += _compare_field(key, path, side, of.get(path), nf.get(path), of)
    return out


def _parent_present(path: str, fields: dict) -> bool:
    """Whether the field's container existed in this version (only then is the field itself new)."""
    if path.endswith(("[]", "{}")):
        return path[:-2] in fields
    cut = max(path.rfind("."), path.rfind("|"))
    return cut <= 0 or path[:cut] in fields


def _compare_field(key: str, path: str, side: str, old: dict | None, new: dict | None, old_fields: dict) -> list:
    if old is None and new is not None:
        if not _parent_present(path, old_fields):
            return []  # inside a new container: reported at the container
        if side == "input" and new["required"]:
            return [Change(key, path, "new required input field", True)]
        return [Change(key, path, f"new {side} field", False)]
    if new is None and old is not None:
        if side == "input":
            return [Change(key, path, "input field removed (callers sending it are refused)", True)]
        return [Change(key, path, "output field removed", True)]
    assert old is not None and new is not None
    out = []
    if old["kind"] != new["kind"]:
        out.append(Change(key, path, f"type {old['kind']} -> {new['kind']}", True))
    elif old["kind"] == "union" and old.get("members") != new.get("members"):
        lost = [m for m in old.get("members", []) if m not in new.get("members", [])]
        gained = [m for m in new.get("members", []) if m not in old.get("members", [])]
        if side == "input" and lost:
            out.append(Change(key, path, f"input variants removed: {lost}", True))
        if side == "output" and gained:
            out.append(Change(key, path, f"new output variants: {gained}", True))
        if (side == "input" and gained) or (side == "output" and lost):
            out.append(Change(key, path, f"variants {old.get('members')} -> {new.get('members')}", False))
    if old["kind"] == "literal" == new["kind"]:
        lost = [v for v in old["values"] if v not in new["values"]]
        gained = [v for v in new["values"] if v not in old["values"]]
        if side == "input" and lost:
            out.append(Change(key, path, f"input values removed: {lost}", True))
        if side == "output" and gained:
            out.append(Change(key, path, f"new output values: {gained} (exhaustive switches must handle them)", False))
        if side == "output" and lost:
            out.append(Change(key, path, f"output values no longer sent: {lost}", False))
        if side == "input" and gained:
            out.append(Change(key, path, f"new input values: {gained}", False))
    if side == "input" and not old["required"] and new["required"]:
        out.append(Change(key, path, "optional input field is now required", True))
    if side == "output" and old["required"] and not new["required"]:
        out.append(Change(key, path, "output field may now be missing", True))
    if side == "output" and not old["nullable"] and new["nullable"]:
        out.append(Change(key, path, "output field may now be null", True))
    if side == "input" and old["nullable"] and not new["nullable"]:
        out.append(Change(key, path, "input field no longer accepts null", True))
    return out


def breaking(changes: list[Change]) -> list[Change]:
    return [c for c in changes if c.breaking]


def bump_satisfied(base: str, current: str, needed: str) -> bool:
    """Whether going from version ``base`` to ``current`` is at least the ``needed`` bump."""
    from .release import parse_version

    b, c = parse_version(base), parse_version(current)
    if needed == "major":
        return c[0] > b[0]
    if needed == "minor":
        return c[:2] > b[:2]
    return True


def required_bump(changes: list[Change], version: str) -> str:
    """The smallest version bump the changes need from ``version``: major, minor, or patch.

    From 1.0.0 on the SDKs follow Semantic Versioning for their own surface: a
    breaking change needs a major bump, whether it is a contract version change
    or a break of the SDK surface under the same contract. The SDK major version
    need not equal the contract version; each release declares the contract it
    supports. The 0.x versions are pre-release only and bump the minor version
    instead.
    """
    if breaking(changes):
        return "major" if not version.startswith("0.") else "minor"
    if any(c.what.startswith(("operation added", "new ")) for c in changes):
        return "minor"
    return "patch"
