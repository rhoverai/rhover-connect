"""Read Rhover's partner OpenAPI document into the model the SDK tooling shares.

The SDKs, the local mock server and the compatibility check all start here, so
they read the API the same way. The input is the vendored partner document
(``openapi/partner.json``, a pinned copy of Rhover's published snapshot)
merged with the provisional overlays in ``openapi/overlays/`` that describe
routes the published document does not describe yet. An overlay path that the
vendored document also describes is dropped: the published document always
wins.

Only the JSON Schema that Rhover's documents use is understood. Anything else
is an error rather than a silently weaker type, so a new construct upstream
stops the generator until someone teaches it the construct.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import keyword
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Route families and the SDK client each one belongs to.
FAMILIES = {
    "/v1/app/operations/": "app",
    "/v1/agent/operations/": "person",
}
# Security schemes and the credential each one takes in the SDKs.
SECURITY_SCHEMES = {
    "appSecretKey": "secretKey",
    "assistantConnect": "accessToken",
}
FAMILY_CREDENTIAL = {"app": "secretKey", "person": "accessToken"}

# Keywords that only constrain values; they never change a generated type.
VALUE_KEYWORDS = {
    "$schema",
    "default",
    "deprecated",
    "description",
    "example",
    "examples",
    "exclusiveMaximum",
    "exclusiveMinimum",
    "format",
    "maxItems",
    "maxLength",
    "maximum",
    "minItems",
    "minLength",
    "minimum",
    "multipleOf",
    "pattern",
    "readOnly",
    "title",
    "uniqueItems",
    "writeOnly",
}
# Keywords allowed inside an ``allOf`` member that only adds conditions.
CONDITION_KEYWORDS = {"if", "then", "else", "not", "required", "description"}
OPERATION_NAME = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*")
# Schema names and the contract version are written into the generated SDK code
# as they are, so they must be plain names: a document cannot put code there.
SCHEMA_NAME = re.compile(r"[A-Z][A-Za-z0-9]{0,63}")
CONTRACT_VERSION = re.compile(r"[0-9]{1,4}")


class SchemaError(ValueError):
    """The document uses something the SDK tooling does not understand."""


# ---------------------------------------------------------------------------
# The type model


@dataclass(frozen=True)
class Prim:
    name: str  # string, integer, number, boolean, null


@dataclass(frozen=True)
class Literal:
    values: tuple[Any, ...]


@dataclass(frozen=True)
class Array:
    item: Type


@dataclass(frozen=True)
class Prop:
    name: str
    type: Type
    required: bool
    description: str = ""


@dataclass(frozen=True)
class Object:
    props: tuple[Prop, ...]
    # False: no other properties. True: any other properties (values unknown).
    open: bool
    description: str = ""


@dataclass(frozen=True)
class Map:
    """An object with arbitrary keys."""

    value: Type


@dataclass(frozen=True)
class Union:
    members: tuple[Type, ...]


@dataclass(frozen=True)
class Ref:
    name: str


@dataclass(frozen=True)
class Any_:
    pass


Type = Prim | Literal | Array | Object | Map | Union | Ref | Any_


def check_schema_name(name: Any, where: str) -> str:
    """A components/schemas name the generators may write as a type name, or SchemaError."""
    if not isinstance(name, str) or not SCHEMA_NAME.fullmatch(name) or keyword.iskeyword(name):
        raise SchemaError(
            f"{where}: schema name {name!r} must be a capitalized name of letters and digits (at most 64)"
        )
    return name


def parse_schema(schema: Any, where: str) -> Type:
    """Turn one JSON Schema into the type model."""
    if schema is True or schema == {}:
        return Any_()
    if not isinstance(schema, dict):
        raise SchemaError(f"{where}: schema must be an object, got {schema!r}")
    keys = set(schema)
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/components/schemas/") or keys - {"$ref", "description"}:
            raise SchemaError(f"{where}: only plain $ref to #/components/schemas/ is supported, got {schema!r}")
        return Ref(check_schema_name(ref.rsplit("/", 1)[1], where))
    if "allOf" in schema:
        for i, member in enumerate(schema["allOf"]):
            extra = set(member) - CONDITION_KEYWORDS
            if extra:
                raise SchemaError(f"{where}/allOf/{i}: only conditions (if/then/else/not/required) are supported")
        schema = {k: v for k, v in schema.items() if k != "allOf"}
        keys = set(schema)
    for kw in ("if", "then", "else", "not"):
        if kw in schema:
            raise SchemaError(f"{where}: {kw!r} is supported only inside allOf")
    if "const" in schema:
        return Literal((schema["const"],))
    if "enum" in schema:
        return Literal(tuple(schema["enum"]))
    for combinator in ("anyOf", "oneOf"):
        if combinator in schema:
            if keys & {"properties", "items", "additionalProperties"}:
                raise SchemaError(f"{where}: {combinator} beside properties or items is not supported")
            members = tuple(parse_schema(m, f"{where}/{combinator}/{i}") for i, m in enumerate(schema[combinator]))
            # A sibling "type" only restates what every member already is.
            if "type" in schema and not all(_is_type(m, schema["type"]) for m in members):
                raise SchemaError(f"{where}: {combinator} members disagree with the sibling type {schema['type']!r}")
            return _union(members)
    unknown = keys - VALUE_KEYWORDS - {"type", "properties", "required", "additionalProperties", "items"}
    if unknown:
        raise SchemaError(f"{where}: unsupported keyword(s) {sorted(unknown)}")
    kind = schema.get("type")
    if isinstance(kind, list):
        return _union(tuple(parse_schema({**schema, "type": k}, where) for k in kind))
    if kind == "object" or "properties" in schema:
        return _object(schema, where)
    if kind == "array":
        return Array(parse_schema(schema.get("items", {}), f"{where}/items"))
    if kind in ("string", "integer", "number", "boolean", "null"):
        return Prim(kind)
    if kind is None:
        return Any_()
    raise SchemaError(f"{where}: unsupported type {kind!r}")


def _object(schema: dict, where: str) -> Type:
    props = schema.get("properties", {})
    required = set(schema.get("required", []))
    missing = required - set(props)
    additional = schema.get("additionalProperties", True)
    if missing and additional is False:
        raise SchemaError(f"{where}: required {sorted(missing)} not among the properties")
    if not props and additional is not False:
        value = Any_() if additional is True else parse_schema(additional, f"{where}/additionalProperties")
        return Map(value)
    if additional not in (True, False):
        raise SchemaError(f"{where}: additionalProperties schemas beside properties are not supported")
    return Object(
        props=tuple(
            Prop(
                name=name,
                type=parse_schema(sub, f"{where}/properties/{name}"),
                required=name in required,
                description=sub.get("description", "") if isinstance(sub, dict) else "",
            )
            for name, sub in props.items()
        ),
        open=additional is True,
        description=schema.get("description", ""),
    )


def _is_type(t: Type, kind: str) -> bool:
    if kind == "object":
        return isinstance(t, Object | Map)
    if kind == "array":
        return isinstance(t, Array)
    return t == Prim(kind) or (isinstance(t, Literal) and all(_json_type(v) == kind for v in t.values))


def _json_type(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "integer"
    if isinstance(v, float):
        return "number"
    return "string" if isinstance(v, str) else type(v).__name__


def _union(members: tuple[Type, ...]) -> Type:
    flat: list[Type] = []
    for m in members:
        for x in m.members if isinstance(m, Union) else (m,):
            if x not in flat:
                flat.append(x)
    return flat[0] if len(flat) == 1 else Union(tuple(flat))


def is_nullable(t: Type) -> bool:
    return isinstance(t, Union) and Prim("null") in t.members


def without_null(t: Type) -> Type:
    if not isinstance(t, Union):
        return t
    rest = tuple(m for m in t.members if m != Prim("null"))
    return rest[0] if len(rest) == 1 else Union(rest)


def discriminator(members: tuple[Type, ...]) -> str | None:
    """A required string-literal property whose values tell every object member apart."""
    if not members or not all(isinstance(m, Object) for m in members):
        return None
    candidates = None
    for m in members:
        names = {p.name for p in m.props if p.required and isinstance(p.type, Literal)}
        candidates = names if candidates is None else candidates & names
    for name in sorted(candidates or ()):
        sets = [next(p.type.values for p in m.props if p.name == name) for m in members]
        flat = [v for values in sets for v in values]
        if all(isinstance(v, str) for v in flat) and len(set(flat)) == len(flat):
            return name
    return None


def variant_names(members: tuple[Type, ...]) -> list[str]:
    """Stable names for union members: by discriminator values, else by position."""
    key = discriminator(members)
    if key is None:
        return [f"Option{i + 1}" for i in range(len(members))]
    names = []
    for m in members:
        values = next(p.type.values for p in m.props if p.name == key)
        names.append("Or".join(pascal(v) for v in values))
    return names


# ---------------------------------------------------------------------------
# Operations


@dataclass(frozen=True)
class Operation:
    name: str
    family: str
    path: str
    summary: str
    description: str
    credential: str
    mutation: bool
    max_body_bytes: int
    idempotent: bool
    paginated: bool
    provisional: bool
    input: Type
    output: Type
    input_schema: dict
    output_schema: dict
    tags: tuple[str, ...]
    # The SDK sends a fresh operationId when the caller gives none: a mutation
    # whose input requires one, unless it is copied from another answer.
    auto_operation_id: bool = False

    @property
    def key(self) -> str:
        return f"{self.family}:{self.name}"

    @property
    def sdk_input(self) -> Type:
        """The input the SDKs take: ``operationId`` optional where the SDK fills it in."""
        if not self.auto_operation_id:
            return self.input
        members = self.input.members if isinstance(self.input, Union) else (self.input,)
        relaxed = tuple(_optional_operation_id(m) for m in members)
        return Union(relaxed) if isinstance(self.input, Union) else relaxed[0]


@dataclass
class Api:
    document: dict
    operations: list[Operation]
    schemas: dict[str, Type]
    failure_codes: tuple[str, ...]
    contract_version: str
    overlay_duplicates: list[str] = field(default_factory=list)

    def family(self, family: str) -> list[Operation]:
        return [op for op in self.operations if op.family == family]

    def operation(self, family: str, name: str) -> Operation:
        for op in self.operations:
            if op.family == family and op.name == name:
                return op
        raise KeyError(f"{family}:{name}")


def repo_paths(repo: Path) -> tuple[Path, list[Path]]:
    base = repo / "openapi" / "partner.json"
    overlays = sorted((repo / "openapi" / "overlays").glob("*.json"))
    return base, overlays


def merge(base: dict, overlays: list[tuple[str, dict]]) -> tuple[dict, list[str], set[str]]:
    """Merge overlays into the base document.

    Returns the merged document, the overlay paths the base already
    describes (dropped), and the paths that came from an overlay.
    """
    merged = copy.deepcopy(base)
    duplicates: list[str] = []
    provisional: set[str] = set()
    for name, overlay in overlays:
        for path, item in overlay.get("paths", {}).items():
            if path in merged["paths"]:
                duplicates.append(f"{name}: {path}")
                continue
            merged["paths"][path] = copy.deepcopy(item)
            provisional.add(path)
        for section, entries in overlay.get("components", {}).items():
            target = merged.setdefault("components", {}).setdefault(section, {})
            for key, value in entries.items():
                if key in target and target[key] != value:
                    raise SchemaError(f"{name}: components/{section}/{key} differs from the base document's")
                target[key] = copy.deepcopy(value)
        known = {t["name"] for t in merged.get("tags", [])}
        merged.setdefault("tags", []).extend(t for t in overlay.get("tags", []) if t["name"] not in known)
    return merged, duplicates, provisional


def load(repo: Path) -> Api:
    base_path, overlay_paths = repo_paths(repo)
    base = json.loads(base_path.read_text())
    overlays = [(p.relative_to(repo).as_posix(), json.loads(p.read_text())) for p in overlay_paths]
    return build(base, overlays)


def build(base: dict, overlays: list[tuple[str, dict]] | None = None) -> Api:
    document, duplicates, provisional = merge(base, overlays or [])
    components = document.get("components", {})
    schemas = {
        check_schema_name(name, "components/schemas"): parse_schema(schema, f"components/schemas/{name}")
        for name, schema in components.get("schemas", {}).items()
    }
    operations = []
    for path, item in sorted(document.get("paths", {}).items()):
        family = next((f for prefix, f in FAMILIES.items() if path.startswith(prefix)), None)
        if family is None:
            continue
        if set(item) != {"post"}:
            raise SchemaError(f"{path}: operation routes take POST only, got {sorted(item)}")
        operations.append(_operation(path, family, item["post"], components, path in provisional))
    _check_names(operations)
    copied = _copied_operation_ids(operations, schemas)
    operations = [
        dataclasses.replace(
            op,
            auto_operation_id=op.mutation and _requires_operation_id(op.input) and (op.family, op.name) not in copied,
        )
        for op in operations
    ]
    contract = components.get("parameters", {}).get("ContractVersion1", {}).get("schema", {}).get("const")
    if contract is None:
        raise SchemaError("components/parameters/ContractVersion1 must carry the contract version as const")
    if isinstance(contract, bool) or not CONTRACT_VERSION.fullmatch(str(contract)):
        raise SchemaError(f"the contract version must be a whole number of at most four digits, got {contract!r}")
    failure = components.get("schemas", {}).get("Failure")
    if failure is None:
        raise SchemaError("components/schemas/Failure is missing")
    codes = tuple(failure["properties"]["error"]["properties"]["code"]["enum"])
    return Api(document, operations, schemas, codes, str(contract), duplicates)


def _operation(path: str, family: str, op: dict, components: dict, provisional: bool) -> Operation:
    name = path.rsplit("/", 1)[1]
    where = f"paths/{path}/post"
    if not OPERATION_NAME.fullmatch(name):
        raise SchemaError(f"{where}: operation name {name!r} is not dotted lowercase")
    schemes = sorted({k for req in op.get("security", []) for k in req})
    if len(schemes) != 1 or schemes[0] not in SECURITY_SCHEMES:
        raise SchemaError(f"{where}: expected one known security scheme {sorted(SECURITY_SCHEMES)}, got {schemes}")
    credential = SECURITY_SCHEMES[schemes[0]]
    if credential != FAMILY_CREDENTIAL[family]:
        raise SchemaError(f"{where}: the {family} family takes {FAMILY_CREDENTIAL[family]}, not {credential}")
    params = [_deref(p, components) for p in op.get("parameters", [])]
    if not any(p.get("name") == "Rhover-Contract-Version" for p in params):
        raise SchemaError(f"{where}: Rhover-Contract-Version header parameter missing")
    contract = op.get("x-rhover-contract") or {}
    if "mutation" not in contract or "maxBodyBytes" not in contract:
        raise SchemaError(f"{where}: x-rhover-contract must state mutation and maxBodyBytes")
    body = op.get("requestBody", {}).get("content", {}).get("application/json", {})
    input_schema = body.get("schema", {"type": "object", "properties": {}, "additionalProperties": False})
    out = op.get("responses", {}).get("200", {}).get("content", {}).get("application/json", {})
    if "schema" not in out:
        raise SchemaError(f"{where}: 200 application/json response schema missing")
    output_schema = out["schema"]
    input_type = parse_schema(input_schema, f"{where}/requestBody")
    output_type = parse_schema(output_schema, f"{where}/responses/200")
    if not isinstance(input_type, Object | Union):
        raise SchemaError(f"{where}: the input must be an object")
    mutation = bool(contract["mutation"])
    return Operation(
        name=name,
        family=family,
        path=path,
        summary=op.get("summary", ""),
        description=op.get("description", ""),
        credential=credential,
        mutation=mutation,
        max_body_bytes=int(contract["maxBodyBytes"]),
        idempotent=(not mutation) or _requires_operation_id(input_type),
        paginated=_paginated(input_type, output_type),
        provisional=provisional,
        input=input_type,
        output=output_type,
        input_schema=input_schema,
        output_schema=output_schema,
        tags=tuple(op.get("tags", [])),
    )


def _deref(node: dict, components: dict) -> dict:
    ref = node.get("$ref")
    if not ref:
        return node
    _, _, section, name = ref.split("/", 3)
    return components[section][name]


def _requires_operation_id(t: Type) -> bool:
    """A mutation is safe to repeat when its input requires an operationId.

    Rhover deduplicates by it: repeating the identical input returns the
    first result (``repeated: true``) instead of acting twice.
    """
    members = t.members if isinstance(t, Union) else (t,)
    return all(isinstance(m, Object) and any(p.name == "operationId" and p.required for p in m.props) for m in members)


def _optional_operation_id(t: Type) -> Type:
    assert isinstance(t, Object)
    props = tuple(
        dataclasses.replace(
            p,
            required=False,
            description=(p.description + " Omit it and the SDK sends a fresh one.").strip(),
        )
        if p.name == "operationId"
        else p
        for p in t.props
    )
    return dataclasses.replace(t, props=props)


def _copied_operation_ids(operations: list[Operation], schemas: dict[str, Type]) -> set[tuple[str, str]]:
    """Operations whose ``operationId`` an answer hands over to copy (a preview's ``confirmation``).

    An output object naming one operation (``operation`` with a single
    literal value) beside an ``input`` that carries an ``operationId`` is the
    exact input to send next; the SDK must never replace that id.
    """
    found: set[tuple[str, str]] = set()

    def walk(t: Type, family: str, seen: frozenset[str]) -> None:
        if isinstance(t, Ref):
            if t.name not in seen and t.name in schemas:
                walk(schemas[t.name], family, seen | {t.name})
        elif isinstance(t, Union):
            for m in t.members:
                walk(m, family, seen)
        elif isinstance(t, Array):
            walk(t.item, family, seen)
        elif isinstance(t, Map):
            walk(t.value, family, seen)
        elif isinstance(t, Object):
            props = {p.name: p.type for p in t.props}
            named, given = props.get("operation"), props.get("input")
            if (
                isinstance(named, Literal)
                and len(named.values) == 1
                and isinstance(given, Object)
                and any(p.name == "operationId" for p in given.props)
            ):
                found.add((family, str(named.values[0])))
            for p in t.props:
                walk(p.type, family, seen)

    for op in operations:
        walk(op.output, op.family, frozenset())
    return found


def _paginated(inp: Type, out: Type) -> bool:
    """Cursor pagination: input cursor, output items + hasMore + cursor."""
    if not (isinstance(inp, Object) and isinstance(out, Object)):
        return False
    ins = {p.name for p in inp.props}
    outs = {p.name: p for p in out.props}
    return (
        "cursor" in ins
        and {"items", "hasMore", "cursor"} <= set(outs)
        and isinstance(outs["items"].type, Array)
        and outs["items"].required
        and outs["hasMore"].required
    )


def _check_names(operations: list[Operation]) -> None:
    """Dotted names become nested namespaces: no name may be another's prefix."""
    for family in set(FAMILY_CREDENTIAL):
        names = sorted(op.name for op in operations if op.family == family)
        for a in names:
            for b in names:
                if b.startswith(a + "."):
                    raise SchemaError(f"{family}: {a!r} is both an operation and a namespace of {b!r}")


def pascal(name: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in re.split(r"[^A-Za-z0-9]+", name) if part)


def first_paragraph(text: str) -> str:
    """The description's first paragraph, without the read-only marker."""
    paragraphs = [p.strip() for p in text.strip().split("\n\n") if p.strip()]
    paragraphs = [p for p in paragraphs if p not in ("**Read only.**", "**Changes data.**")]
    return " ".join(paragraphs[0].split()) if paragraphs else ""
