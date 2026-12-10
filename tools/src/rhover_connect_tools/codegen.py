"""Generate the SDKs' typed surface from the merged OpenAPI model.

One model (``openapi.py``) feeds both languages, so the TypeScript and Python
SDKs name and shape every operation the same way:

- ``packages/sdk-js/src/generated/operations.ts``: input and output types,
  operation metadata, and the dotted-name namespaces of each client.
- ``python/src/rhover/_generated/``: the same as ``TypedDict`` types, metadata
  and synchronous and asynchronous namespace classes.
- ``openapi/sdk-surface.json``: the public surface the compatibility check
  compares between versions.

Text from the document (descriptions) only ever lands in comments and
docstrings, escaped. Everything written as code is checked first: operation
names, schema names (also where a ``$ref`` names one) and the contract version
against strict patterns in ``openapi.py``, property names here. A document
cannot inject code into the SDKs or their package metadata; the tests feed the
generators hostile documents to keep it so.
"""

from __future__ import annotations

import hashlib
import json
import keyword
import re
from dataclasses import dataclass
from pathlib import Path

from .openapi import (
    Any_,
    Api,
    Array,
    Literal,
    Map,
    Object,
    Operation,
    Prim,
    Ref,
    SchemaError,
    Type,
    Union,
    first_paragraph,
    pascal,
    variant_names,
)

TS_OUT = Path("packages/sdk-js/src/generated/operations.ts")
PY_OUT_DIR = Path("python/src/rhover/_generated")
SURFACE_OUT = Path("openapi/sdk-surface.json")
# The package metadata declaring the contract version each SDK release supports.
JS_PACKAGE = Path("packages/sdk-js/package.json")
PY_PROJECT = Path("python/pyproject.toml")
PY_CONTRACT = re.compile(r'^\[tool\.rhover\]\ncontract-version = "[^"\n]*"$', re.MULTILINE)
# Used with fullmatch: `$` would also accept a name that ends in a line break.
TS_IDENT = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
PY_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Members the hand-written clients define; a namespace root may not shadow one.
PAGINATE_DOC = '        """Every item of a cursor-paginated operation, following ``cursor`` while ``hasMore``."""'
RESERVED_ROOTS = {"call", "follow", "paginate", "mode", "baseUrl", "base_url", "close", "aclose", "constructor"}


def type_prefix(op: Operation) -> str:
    """Type-name stem: ``request.own.list`` -> ``RequestOwnList``; app routes get ``App``."""
    stem = pascal(op.name)
    if op.family == "app":
        return stem if stem.startswith("App") else "App" + stem
    return stem


def source_digest(repo: Path, api: Api) -> str:
    """One digest of every input document, recorded in each generated file."""
    h = hashlib.sha256()
    for rel in ["openapi/partner.json", *sorted(p.as_posix() for p in (repo / "openapi" / "overlays").glob("*.json"))]:
        path = repo / rel if not Path(rel).is_absolute() else Path(rel)
        h.update(path.relative_to(repo).as_posix().encode() + b"\0" + path.read_bytes() + b"\0")
    return h.hexdigest()


def header_sources(repo: Path) -> list[str]:
    overlays = sorted(p.relative_to(repo).as_posix() for p in (repo / "openapi" / "overlays").glob("*.json"))
    return ["openapi/partner.json", *overlays]


# ---------------------------------------------------------------------------
# Namespaces


def namespace_tree(ops: list[Operation]) -> dict:
    """Nested dict of name segments; leaves are operations."""
    tree: dict = {}
    for op in ops:
        parts = op.name.split(".")
        if parts[0] in RESERVED_ROOTS:
            raise SchemaError(f"{op.key}: namespace {parts[0]!r} would shadow a client member")
        node = tree
        for part in parts[:-1]:
            node = node.setdefault(part, {})
            if isinstance(node, Operation):
                raise SchemaError(f"{op.key}: {part!r} is already an operation")
        node[parts[-1]] = op
    return tree


# ---------------------------------------------------------------------------
# TypeScript


def ts_comment(text: str, indent: str) -> list[str]:
    text = text.strip().replace("*/", "*\\/")
    if not text:
        return []
    lines = text.split("\n")
    if len(lines) == 1:
        return [f"{indent}/** {lines[0]} */"]
    return [f"{indent}/**", *[f"{indent} *{(' ' + line) if line else ''}" for line in lines], f"{indent} */"]


def ts_key(name: str) -> str:
    return name if TS_IDENT.fullmatch(name) else json.dumps(name)


def ts_type(t: Type, indent: str = "") -> str:
    if isinstance(t, Prim):
        return {"integer": "number", "number": "number", "string": "string", "boolean": "boolean", "null": "null"}[
            t.name
        ]
    if isinstance(t, Literal):
        return " | ".join(json.dumps(v) for v in t.values)
    if isinstance(t, Array):
        inner = ts_type(t.item, indent)
        return f"Array<{inner}>"
    if isinstance(t, Map):
        return f"Record<string, {ts_type(t.value, indent)}>"
    if isinstance(t, Union):
        return " | ".join(ts_type(m, indent) for m in t.members)
    if isinstance(t, Ref):
        return t.name
    if isinstance(t, Any_):
        return "unknown"
    if isinstance(t, Object):
        if not t.props and not t.open:
            return "Record<string, never>"
        inner = indent + "  "
        lines = ["{"]
        for p in t.props:
            lines += ts_comment(p.description, inner)
            lines.append(f"{inner}{ts_key(p.name)}{'' if p.required else '?'}: {ts_type(p.type, inner)};")
        if t.open:
            lines.append(f"{inner}[key: string]: unknown;")
        lines.append(f"{indent}}}")
        return "\n".join(lines)
    raise SchemaError(f"no TypeScript for {t!r}")


def ts_namespaces(tree: dict, family: str, indent: str) -> list[str]:
    lines = []
    inner = indent + "  "
    for key in sorted(tree):
        node = tree[key]
        if not PY_IDENT.fullmatch(key):
            raise SchemaError(f"{family}: name segment {key!r} is not an identifier")
        if isinstance(node, Operation):
            prefix = type_prefix(node)
            optional = "?" if not _input_required(node) else ""
            lines += ts_comment(_doc(node), indent)
            arg = "input ?? {}" if optional else "input"
            lines.append(
                f"{indent}{key}: (input{optional}: {prefix}Input, options?: RequestOptions): "
                f"Promise<{prefix}Output> => call({json.dumps(node.name)}, {arg}, options),"
            )
        else:
            lines.append(f"{indent}{key}: {{")
            lines += ts_namespaces(node, family, inner)
            lines.append(f"{indent}}},")
    return lines


def _doc(op: Operation) -> str:
    text = first_paragraph(op.description) or op.summary
    if op.provisional:
        text += "\n\nProvisional: described by the SDK's overlay until Rhover's published document describes it."
    return text


def _input_required(op: Operation) -> bool:
    inp = op.sdk_input
    members = inp.members if isinstance(inp, Union) else (inp,)
    return any(isinstance(m, Object) and any(p.required for p in m.props) for m in members) or isinstance(inp, Union)


def generate_ts(repo: Path, api: Api) -> str:
    out = [
        "// Generated by `uv run rc-sdk generate` from "
        + ", ".join(header_sources(repo))
        + f" (sources sha256 {source_digest(repo, api)[:16]}).",
        "// Do not edit: change the documents and run the generator again.",
        "",
        'import type { RequestOptions } from "../options.js";',
        "",
        "/** The `Rhover-Contract-Version` every operation is called with. */",
        f"export const CONTRACT_VERSION = {json.dumps(api.contract_version)};",
        "",
        "/** Every failure `code` the API documents. */",
        f"export const FAILURE_CODES = {json.dumps(list(api.failure_codes))} as const;",
        "export type FailureCode = (typeof FAILURE_CODES)[number];",
        "",
    ]
    for name, t in sorted(api.schemas.items()):
        out.append(f"export type {name} = {ts_type(t)};")
        out.append("")
    for family in ("app", "person"):
        ops = api.family(family)
        for op in ops:
            prefix = type_prefix(op)
            out += ts_comment(f"Input of `{op.name}` ({family} route).", "")
            out.append(f"export type {prefix}Input = {ts_type(op.sdk_input)};")
            out += ts_comment(f"Output of `{op.name}` ({family} route).", "")
            out.append(f"export type {prefix}Output = {ts_type(op.output)};")
            out.append("")
        iface = "AppOperations" if family == "app" else "PersonOperations"
        out += ts_comment(f"The {family} routes' operations by name, with their input and output types.", "")
        out.append(f"export interface {iface} {{")
        for op in ops:
            prefix = type_prefix(op)
            out.append(f"  {json.dumps(op.name)}: {{ input: {prefix}Input; output: {prefix}Output }};")
        out.append("}")
        out.append("")
        paginated = [op for op in ops if op.paginated]
        alias = "AppPaginatedOperation" if family == "app" else "PersonPaginatedOperation"
        out.append(f"export type {alias} = {' | '.join(json.dumps(op.name) for op in paginated) or 'never'};")
        out.append("")
        const = "APP_OPERATIONS" if family == "app" else "PERSON_OPERATIONS"
        out.append(f"export const {const} = {{")
        for op in ops:
            out.append(
                f"  {json.dumps(op.name)}: {{ path: {json.dumps(op.path)}, mutation: {_js(op.mutation)}, "
                f"idempotent: {_js(op.idempotent)}, autoOperationId: {_js(op.auto_operation_id)}, "
                f"paginated: {_js(op.paginated)}, provisional: {_js(op.provisional)}, "
                f"maxBodyBytes: {op.max_body_bytes} }},"
            )
        out.append(f"}} as const satisfies Record<keyof {iface}, OperationInfo>;")
        out.append("")
        call_type = "AppCall" if family == "app" else "PersonCall"
        out.append(
            f'export type {call_type} = <K extends keyof {iface}>(name: K, input: {iface}[K]["input"], '
            f'options?: RequestOptions) => Promise<{iface}[K]["output"]>;'
        )
        out.append("")
        fn = "appNamespaces" if family == "app" else "personNamespaces"
        out += ts_comment(f"The {family} client's operations as nested namespaces (`a.b.c` is `client.a.b.c`).", "")
        out.append(f"export function {fn}(call: {call_type}) {{")
        out.append("  return {")
        out += ts_namespaces(namespace_tree(ops), family, "    ")
        out.append("  };")
        out.append("}")
        out.append("")
        ns_type = "AppNamespaces" if family == "app" else "PersonNamespaces"
        out.append(f"export type {ns_type} = ReturnType<typeof {fn}>;")
        out.append("")
    out.insert(
        out.index("/** Every failure `code` the API documents. */"),
        "\n".join(
            [
                "/** What the SDK knows about an operation, from the document. */",
                "export interface OperationInfo {",
                "  /** The route, relative to the API origin. */",
                "  readonly path: string;",
                "  /** Whether it can change data (`x-rhover-contract.mutation`). */",
                "  readonly mutation: boolean;",
                "  /** Safe to repeat: a read, or a mutation deduplicated by a required `operationId`. */",
                "  readonly idempotent: boolean;",
                "  /** The SDK sends a fresh `operationId` when the input has none. */",
                "  readonly autoOperationId: boolean;",
                "  /** Cursor pagination: input `cursor`, output `items`, `hasMore` and `cursor`. */",
                "  readonly paginated: boolean;",
                "  /** Described by the SDK's overlay, not yet by Rhover's published document. */",
                "  readonly provisional: boolean;",
                "  /** The largest JSON body the route accepts. */",
                "  readonly maxBodyBytes: number;",
                "}",
                "",
            ]
        ),
    )
    return "\n".join(out).rstrip() + "\n"


def _js(v: bool) -> str:
    return "true" if v else "false"


# ---------------------------------------------------------------------------
# Python


@dataclass
class PyTypes:
    """TypedDict definitions in dependency order, children first."""

    defs: list[str]
    names: set[str]

    def add(self, name: str, text: str) -> None:
        if name in self.names:
            raise SchemaError(f"Python type name {name!r} generated twice")
        self.names.add(name)
        self.defs.append(text)


def py_docstring(text: str, indent: str) -> list[str]:
    text = text.strip().replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
    if not text:
        return []
    lines = text.split("\n")
    if len(lines) == 1 and not lines[0].endswith('"'):
        return [f'{indent}"""{lines[0]}"""']
    return [f'{indent}"""{lines[0]}', *[f"{indent}{line}" if line else "" for line in lines[1:]], f'{indent}"""']


def py_literal(v: object) -> str:
    if v is None:
        return "None"
    if isinstance(v, bool):
        return "True" if v else "False"
    if isinstance(v, int | float):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v)
    raise SchemaError(f"no Python literal for {v!r}")


def py_type(t: Type, name: str, types: PyTypes) -> str:
    """The annotation for t; named TypedDicts for objects are added to types."""
    if isinstance(t, Prim):
        return {"integer": "int", "number": "float", "string": "str", "boolean": "bool", "null": "None"}[t.name]
    if isinstance(t, Literal):
        return f"Literal[{', '.join(py_literal(v) for v in t.values)}]"
    if isinstance(t, Array):
        return f"list[{py_type(t.item, name + 'Item', types)}]"
    if isinstance(t, Map):
        return f"dict[str, {py_type(t.value, name + 'Value', types)}]"
    if isinstance(t, Union):
        objects = [m for m in t.members if isinstance(m, Object)]
        variant = dict(zip(map(id, objects), variant_names(tuple(objects)), strict=True)) if len(objects) > 1 else {}
        parts = [py_type(m, name + variant[id(m)] if id(m) in variant else name, types) for m in t.members]
        return " | ".join(dict.fromkeys(parts))
    if isinstance(t, Ref):
        return t.name
    if isinstance(t, Any_):
        return "Any"
    if isinstance(t, Object):
        py_typeddict(t, name, types)
        return name
    raise SchemaError(f"no Python for {t!r}")


def py_typeddict(t: Object, name: str, types: PyTypes, doc: str = "") -> None:
    fields = []
    for p in t.props:
        ann = py_type(p.type, name + pascal(p.name), types)
        fields.append((p, ann if p.required else f"NotRequired[{ann}]"))
    functional = any(not PY_IDENT.fullmatch(p.name) or keyword.iskeyword(p.name) for p, _ in fields)
    lines: list[str] = []
    if functional:
        body = ", ".join(f"{json.dumps(p.name)}: {ann}" for p, ann in fields)
        lines.append(f"{name} = TypedDict({json.dumps(name)}, {{{body}}})")
        if doc or t.description:
            lines.insert(0, "# " + first_paragraph(doc or t.description).replace("\n", " "))
    else:
        lines.append(f"class {name}(TypedDict):")
        lines += py_docstring(doc or t.description, "    ")
        for p, ann in fields:
            lines.append(f"    {p.name}: {ann}")
            lines += py_docstring(p.description, "    ")
        if len(lines) == 1:
            lines.append("    pass")
    types.add(name, "\n".join(lines))


def py_root(t: Type, name: str, types: PyTypes, doc: str) -> None:
    if isinstance(t, Object):
        py_typeddict(t, name, types, doc)
    else:
        ann = py_type(t, name, types)
        if ann == name:
            return
        types.add(name, f"{name} = {ann}\n" + ("\n".join(f"# {line}" for line in doc.split("\n")) if doc else ""))


def generate_py_types(repo: Path, api: Api) -> str:
    types = PyTypes([], set())
    for name, t in sorted(api.schemas.items()):
        py_root(t, name, types, f"The `{name}` schema.")
    for op in api.operations:
        prefix = type_prefix(op)
        py_root(op.sdk_input, prefix + "Input", types, f"Input of ``{op.name}`` ({op.family} route).")
        py_root(op.output, prefix + "Output", types, f"Output of ``{op.name}`` ({op.family} route).")
    head = [
        _py_header(repo, api),
        '"""Input and output types of every operation, as ``TypedDict`` (plain ``dict`` at run time)."""',
        "",
        "from __future__ import annotations",
        "",
        "from typing import Any, Literal, NotRequired, TypedDict",
        "",
        '__all__ = ["Any"]',
        "",
    ]
    body = "\n\n\n".join(types.defs)
    exported = sorted(types.names)
    text = "\n".join(head) + "\n" + body + "\n"
    text = text.replace(
        '__all__ = ["Any"]', "__all__ = [\n" + "".join(f"    {json.dumps(n)},\n" for n in exported) + "]"
    )
    return text


def _py_header(repo: Path, api: Api) -> str:
    return (
        f"# Generated by `uv run rc-sdk generate` from {', '.join(header_sources(repo))}\n"
        f"# (sources sha256 {source_digest(repo, api)[:16]}). Do not edit: change the documents and run the\n"
        "# generator again."
    )


def generate_py_operations(repo: Path, api: Api) -> str:
    lines = [
        _py_header(repo, api),
        '"""What the SDK knows about each operation, from the document."""',
        "",
        "from __future__ import annotations",
        "",
        "from typing import Final, NamedTuple",
        "",
        "",
        "class OperationInfo(NamedTuple):",
        '    """Route and behavior of one operation."""',
        "",
        "    path: str",
        "    mutation: bool",
        "    idempotent: bool",
        "    auto_operation_id: bool",
        "    paginated: bool",
        "    provisional: bool",
        "    max_body_bytes: int",
        "",
        "",
        f"CONTRACT_VERSION: Final = {json.dumps(api.contract_version)}",
        f"FAILURE_CODES: Final = ({', '.join(json.dumps(c) for c in api.failure_codes)},)",
        "",
    ]
    for family in ("app", "person"):
        const = "APP_OPERATIONS" if family == "app" else "PERSON_OPERATIONS"
        lines.append(f"{const}: Final[dict[str, OperationInfo]] = {{")
        for op in api.family(family):
            lines.append(
                f"    {json.dumps(op.name)}: OperationInfo({json.dumps(op.path)}, {op.mutation}, {op.idempotent}, "
                f"{op.auto_operation_id}, {op.paginated}, {op.provisional}, {op.max_body_bytes}),"
            )
        lines.append("}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def py_items_type(op: Operation) -> str:
    """The Python name of a paginated operation's item type."""
    return type_prefix(op) + "Output" + "Items" + "Item"


def generate_py_namespaces(repo: Path, api: Api) -> str:
    imports: set[str] = set()
    classes: list[str] = []
    mixins: list[str] = []
    for family in ("app", "person"):
        ops = api.family(family)
        tree = namespace_tree(ops)
        fam = "App" if family == "app" else "Person"
        for is_async in (False, True):
            kind = "Async" if is_async else ""
            caller = "_AsyncCaller" if is_async else "_SyncCaller"

            def emit(node: dict, path: list[str], is_async=is_async, kind=kind, caller=caller, fam=fam) -> str:
                cls = f"_{kind}{fam}{''.join(pascal(p) for p in path)}Namespace"
                body = [f"class {cls}:", f'    """``{".".join(path)}`` operations."""', ""]
                body.append(f"    def __init__(self, client: {caller}) -> None:")
                body.append("        self._c = client")
                for key in sorted(k for k, v in node.items() if not isinstance(v, Operation)):
                    child = emit(node[key], [*path, key])
                    body.append(f"        self.{key} = {child}(client)")
                for key in sorted(k for k, v in node.items() if isinstance(v, Operation)):
                    op = node[key]
                    prefix = type_prefix(op)
                    imports.update({prefix + "Input", prefix + "Output"})
                    default = " | None = None" if not _input_required(op) else ""
                    body.append("")
                    body.append(
                        f"    {'async ' if is_async else ''}def {key}(self, input: {prefix}Input{default}, /, *, "
                        f"timeout: float | None = None, max_retries: int | None = None) -> {prefix}Output:"
                    )
                    body += py_docstring(_doc(op), "        ")
                    arg = "input or {}" if default else "input"
                    body.append(
                        f"        return cast({json.dumps(prefix + 'Output')}, "
                        f"{'await ' if is_async else ''}self._c._call({json.dumps(op.name)}, {arg}, "
                        "timeout=timeout, max_retries=max_retries))"
                    )
                classes.append("\n".join(body))
                return cls

            roots = {}
            for key in sorted(tree):
                node = tree[key]
                if isinstance(node, Operation):
                    raise SchemaError(f"{node.key}: a top-level operation needs a dotted name")
                roots[key] = emit(node, [key])
            mixin = f"{kind}{fam}Operations"
            m = [
                f"class {mixin}:",
                f'    """The {family} routes\' operations: ``client.a.b.c(...)`` calls ``a.b.c``."""',
                "",
            ]
            for key, cls in roots.items():
                m.append(f"    {key}: {cls}")
            m.append("")
            m.append(f"    def _bind_operations(self, client: {caller}) -> None:")
            for key, cls in roots.items():
                m.append(f"        self.{key} = {cls}(client)")
            # Typed call() and paginate() overloads.
            aw = "async " if is_async else ""
            for op in ops:
                prefix = type_prefix(op)
                m.append("")
                m.append("    @overload")
                m.append(
                    f"    {aw}def call(self, operation: Literal[{json.dumps(op.name)}], input: {prefix}Input, /, *, "
                    f"timeout: float | None = None, max_retries: int | None = None) -> {prefix}Output: ..."
                )
            m.append("")
            m.append(
                f"    {aw}def call(self, operation: str, input: Mapping[str, Any], /, *, timeout: float | None = None, "
                "max_retries: int | None = None) -> Any:"
            )
            m.append(f'        """Call any {family} operation by name: ``call("a.b.c", {{...}})``."""')
            m.append(
                f"        return {'await ' if is_async else ''}self._call(operation, input, "
                "timeout=timeout, max_retries=max_retries)"
            )
            paginated = [op for op in ops if op.paginated]
            it = "AsyncIterator" if is_async else "Iterator"
            for op in paginated:
                prefix = type_prefix(op)
                item = py_items_type(op)
                imports.add(item)
                imports.add(prefix + "Input")
                if len(paginated) == 1:
                    # One operation: a plain typed method (an overload needs two).
                    m.append("")
                    m.append(
                        f"    def paginate(self, operation: Literal[{json.dumps(op.name)}], "
                        f"input: {prefix}Input | None = None, /, *, timeout: float | None = None, "
                        f"max_retries: int | None = None) -> {it}[{item}]:"
                    )
                    m.append(PAGINATE_DOC)
                    m.append(
                        "        return cast(" + json.dumps(f"{it}[{item}]") + ", self._paginate(operation, "
                        "dict(input or {}), timeout=timeout, max_retries=max_retries))"
                    )
                    continue
                m.append("")
                m.append("    @overload")
                m.append(
                    f"    def paginate(self, operation: Literal[{json.dumps(op.name)}], "
                    f"input: {prefix}Input | None = None, /, *, timeout: float | None = None, "
                    f"max_retries: int | None = None) -> {it}[{item}]: ..."
                )
            if len(paginated) > 1:
                m.append("")
                m.append(
                    "    def paginate(self, operation: str, input: Mapping[str, Any] | None = None, /, *, "
                    f"timeout: float | None = None, max_retries: int | None = None) -> {it}[Any]:"
                )
                m.append(
                    '        """Every item of a cursor-paginated operation, following ``cursor`` while ``hasMore``."""'
                )
                m.append(
                    "        return self._paginate(operation, input or {}, timeout=timeout, max_retries=max_retries)"
                )
            m.append("")
            m.append("    if TYPE_CHECKING:")
            m.append("")
            m.append(
                f"        {aw}def _call(self, operation: str, input: Mapping[str, Any], /, *, "
                "timeout: float | None, max_retries: int | None) -> Any: ..."
            )
            if paginated:
                m.append("")
                m.append(
                    "        def _paginate(self, operation: str, input: Mapping[str, Any], /, *, "
                    f"timeout: float | None, max_retries: int | None) -> {it}[Any]: ..."
                )
            mixins.append("\n".join(m))
    head = [
        _py_header(repo, api),
        '"""Each client\'s operations as nested namespaces, with typed ``call`` and ``paginate``."""',
        "",
        "from __future__ import annotations",
        "",
        "from collections.abc import AsyncIterator, Iterator, Mapping",
        "from typing import TYPE_CHECKING, Any, Literal, Protocol, cast, overload",
        "",
        "from .types import (",
        *[f"    {name}," for name in sorted(imports)],
        ")",
        "",
        "",
        "class _SyncCaller(Protocol):",
        "    def _call(self, operation: str, input: Mapping[str, Any], /, *, timeout: float | None, "
        "max_retries: int | None) -> Any: ...",
        "",
        "",
        "class _AsyncCaller(Protocol):",
        "    async def _call(self, operation: str, input: Mapping[str, Any], /, *, timeout: float | None, "
        "max_retries: int | None) -> Any: ...",
    ]
    return "\n".join(head) + "\n\n\n" + "\n\n\n".join(classes + mixins) + "\n"


# ---------------------------------------------------------------------------
# The public surface, for the compatibility check


def flatten(t: Type, path: str, required: bool, schemas: dict[str, Type], out: dict, seen: frozenset = frozenset()):
    """Flatten a type into ``path -> descriptor`` entries.

    A descriptor names the kind (``string``, ``object``, ``string|null``,
    ``literal``...), whether the field is required, and literal values.
    """
    nullable = isinstance(t, Union) and Prim("null") in t.members
    core = t
    if nullable:
        rest = tuple(m for m in t.members if m != Prim("null"))
        core = rest[0] if len(rest) == 1 else Union(rest)
    if isinstance(core, Ref):
        if core.name in seen:
            out[path] = {"kind": f"ref:{core.name}", "required": required, "nullable": nullable}
            return
        flatten(schemas[core.name], path, required, schemas, out, seen | {core.name})
        if nullable:
            out[path]["nullable"] = True
        return
    entry: dict = {"required": required, "nullable": nullable}
    if isinstance(core, Prim):
        entry["kind"] = core.name
    elif isinstance(core, Literal):
        entry["kind"] = "literal"
        entry["values"] = sorted(core.values, key=json.dumps)
    elif isinstance(core, Array):
        entry["kind"] = "array"
        flatten(core.item, path + "[]", True, schemas, out, seen)
    elif isinstance(core, Map):
        entry["kind"] = "map"
        flatten(core.value, path + "{}", True, schemas, out, seen)
    elif isinstance(core, Any_):
        entry["kind"] = "any"
    elif isinstance(core, Object):
        entry["kind"] = "object"
        entry["open"] = core.open
        for p in core.props:
            flatten(p.type, f"{path}.{p.name}", p.required, schemas, out, seen)
    elif isinstance(core, Union):
        objects = [m for m in core.members if isinstance(m, Object)]
        names = dict(zip(map(id, objects), variant_names(tuple(objects)), strict=True))
        kinds = []
        for i, m in enumerate(core.members):
            if isinstance(m, Object):
                label = names[id(m)]
                kinds.append(f"object:{label}")
                flatten(m, f"{path}|{label}", True, schemas, out, seen)
            else:
                sub: dict = {}
                flatten(m, f"{path}|{i}", True, schemas, sub, seen)
                kinds.append(sub[f"{path}|{i}"]["kind"])
                out.update(sub)
        entry["kind"] = "union"
        entry["members"] = kinds
    out[path] = entry


def surface(api: Api) -> dict:
    ops = {}
    for op in api.operations:
        fields: dict = {}
        flatten(op.sdk_input, "input", True, api.schemas, fields)
        flatten(op.output, "output", True, api.schemas, fields)
        ops[op.key] = {
            "path": op.path,
            "typePrefix": type_prefix(op),
            "mutation": op.mutation,
            "idempotent": op.idempotent,
            "paginated": op.paginated,
            "provisional": op.provisional,
            "fields": dict(sorted(fields.items())),
        }
    return {
        "contractVersion": api.contract_version,
        "failureCodes": sorted(api.failure_codes),
        "operations": dict(sorted(ops.items())),
    }


def generate_surface(api: Api) -> str:
    return json.dumps(surface(api), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def js_package_with_contract(repo: Path, api: Api) -> str:
    """``packages/sdk-js/package.json`` declaring the contract version as ``rhover.contractVersion``."""
    package = json.loads((repo / JS_PACKAGE).read_text())
    package["rhover"] = {"contractVersion": api.contract_version}
    return json.dumps(package, indent=2, ensure_ascii=False) + "\n"


def py_project_with_contract(repo: Path, api: Api) -> str:
    """``python/pyproject.toml`` declaring the contract version as ``[tool.rhover] contract-version``."""
    text = (repo / PY_PROJECT).read_text()
    new, count = PY_CONTRACT.subn(f'[tool.rhover]\ncontract-version = "{api.contract_version}"', text, count=1)
    if count != 1:
        raise SchemaError(f'{PY_PROJECT} needs a [tool.rhover] table whose first line is contract-version = "..."')
    return new


# ---------------------------------------------------------------------------


def outputs(repo: Path, api: Api) -> dict[Path, str]:
    if api.overlay_duplicates:
        raise SchemaError(
            "overlay paths the vendored document now describes (delete them, or run `rc-sdk sync`): "
            + ", ".join(api.overlay_duplicates)
        )
    return {
        TS_OUT: generate_ts(repo, api),
        PY_OUT_DIR / "__init__.py": _py_header(repo, api)
        + '\n"""Generated from Rhover\'s partner OpenAPI document."""\n',
        PY_OUT_DIR / "types.py": generate_py_types(repo, api),
        PY_OUT_DIR / "operations.py": generate_py_operations(repo, api),
        PY_OUT_DIR / "namespaces.py": generate_py_namespaces(repo, api),
        SURFACE_OUT: generate_surface(api),
        JS_PACKAGE: js_package_with_contract(repo, api),
        PY_PROJECT: py_project_with_contract(repo, api),
    }


def stale(repo: Path, api: Api) -> list[Path]:
    """Generated files whose committed content differs from a fresh generation."""
    found = []
    for rel, text in outputs(repo, api).items():
        path = repo / rel
        if not path.is_file() or path.read_text() != text:
            found.append(rel)
    expected = {rel for rel in outputs(repo, api) if rel.parent == PY_OUT_DIR}
    for extra in (repo / PY_OUT_DIR).glob("*.py"):
        if extra.relative_to(repo) not in expected:
            found.append(extra.relative_to(repo))
    return found


def write(repo: Path, api: Api) -> list[Path]:
    written = []
    for rel, text in outputs(repo, api).items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file() or path.read_text() != text:
            path.write_text(text)
            written.append(rel)
    return written
