"""Build the smallest value that satisfies a tool schema.

Every generation stage sends the exact `tool_schema` its answer must satisfy,
so a value can be derived from the schema itself rather than hand-written per
stage. That is what lets the whole pipeline — every stage, to completion — run
with no provider and no money, which the offline bench has relied on since the
measurement work and which `fixture_provider` now offers to a local
development environment as well.

It is deliberately dumb about clinical meaning. It does not know what a good
rehabilitation plan looks like and must never be used to judge one. It exists
so that a screen, a state machine, a migration or a four-language render can be
exercised end to end without a vendor account.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

__all__ = ["SchemaSynthesisError", "resolve_ref", "synthesise"]


class SchemaSynthesisError(RuntimeError):
    """The schema asked for something this synthesiser cannot build."""


def _resolve(schema: dict[str, Any], root: dict[str, Any], path: str) -> dict[str, Any]:
    """Follow a local `$ref` to its definition.

    Pydantic emits every enum and nested model as a `$ref` into `$defs`, so a
    synthesiser that does not follow references answers a Literal field with a
    free-text string and the stage rejects it. Only in-document references are
    followed; anything remote is a schema this code has no business inventing.
    """
    seen = 0
    while isinstance(schema, dict) and "$ref" in schema:
        seen += 1
        if seen > 20:
            raise SchemaSynthesisError(f"{path}: reference cycle")
        reference = str(schema["$ref"])
        if not reference.startswith("#/"):
            raise SchemaSynthesisError(f"{path}: non-local reference {reference}")
        target: Any = root
        for segment in reference[2:].split("/"):
            segment = segment.replace("~1", "/").replace("~0", "~")
            if not isinstance(target, dict) or segment not in target:
                raise SchemaSynthesisError(f"{path}: cannot resolve {reference}")
            target = target[segment]
        rest = {key: value for key, value in schema.items() if key != "$ref"}
        schema = {**target, **rest} if rest else target
    return schema


def _numeric_floor(schema: dict[str, Any]) -> float:
    """The smallest number the schema allows, taking zero seriously.

    A field declared `ge=0` means zero is legal and usually means "none of
    these", so answering 1 invents a comorbidity, a missing safety fact or a
    prior failure the case never had. Returning the true floor is what lets a
    synthesised profile pass the cross-field rules the stage enforces.
    """
    if "minimum" in schema:
        return float(schema["minimum"])
    if "exclusiveMinimum" in schema:
        return float(schema["exclusiveMinimum"]) + 1
    return 0.0


def _string_for(schema: dict[str, Any], path: str, word: str) -> str:
    """A short word, padded only when the schema demands length.

    Field names were used here first, which produced values like
    `local-medication_evidence_terms`. Several stages validate their own strings
    (a medication term must be a short Latin generic name, an id must match a
    pattern), so a decorated name is rejected and what gets measured is the
    rejection rather than the stage.
    """
    declared_format = str(schema.get("format") or "")
    description = str(schema.get("description") or "")
    name = path.rsplit(".", 1)[-1].split("[")[0]
    # A hand-written JSON schema states its format in prose, because prose is
    # what the model reads. `start_date` is declared `{"type": "string",
    # "description": "ISO 8601 date YYYY-MM-DD"}`, so a synthesiser that reads
    # only `format` answers with a word and the plan is rejected. Reading the
    # description is reading the same instruction the model was given.
    if not declared_format and (
        "YYYY-MM-DD" in description or "ISO 8601 date" in description or name.endswith("_date")
    ):
        declared_format = "date"
    if declared_format == "date":
        return date.today().isoformat()
    if declared_format == "date-time":
        return datetime.now(timezone.utc).isoformat()
    if declared_format in {"uri", "url"}:
        return "https://example.invalid/local-fixture"
    base = word
    minimum = int(schema.get("minLength") or 0)
    if minimum and len(base) < minimum:
        base = base + "x" * (minimum - len(base))
    maximum = int(schema.get("maxLength") or 0)
    if maximum and len(base) > maximum:
        base = base[:maximum]
    return base


def resolve_ref(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    """Public wrapper: follow a local `$ref` against `root`."""
    return _resolve(schema, root, "root")


def synthesise(
    schema: dict[str, Any],
    *,
    path: str = "root",
    depth: int = 0,
    root: dict[str, Any] | None = None,
    word: str = "alpha",
) -> Any:
    """The smallest value that satisfies `schema`.

    Enum first, because an enum is the schema stating the only acceptable
    answers; then type. Arrays honour `minItems`, so a schema demanding at least
    one phase gets one. Depth is bounded so a recursive schema cannot hang.

    `word` is the string every synthesised value is built from. A plan authored
    in Russian or Uzbek Cyrillic is checked against its own script, so a Latin
    placeholder is refused by the language gate; the caller passes the script it
    needs. Nothing here asserts anything about language quality.
    """
    if depth > 14:
        raise SchemaSynthesisError(f"{path}: schema deeper than 14 levels")
    if not isinstance(schema, dict):
        raise SchemaSynthesisError(f"{path}: not a schema object")
    if root is None:
        root = schema
    schema = _resolve(schema, root, path)

    for combinator in ("allOf", "anyOf", "oneOf"):
        if combinator in schema:
            options = schema[combinator]
            if combinator == "allOf":
                merged: dict[str, Any] = {}
                for part in options:
                    if isinstance(part, dict):
                        merged.update(_resolve(part, root, path))
                return synthesise(merged, path=path, depth=depth + 1, root=root, word=word)
            for option in options:
                if not isinstance(option, dict):
                    continue
                resolved = _resolve(option, root, path)
                if resolved.get("type") != "null":
                    return synthesise(resolved, path=path, depth=depth + 1, root=root, word=word)
            return None

    if "const" in schema:
        return schema["const"]
    if schema.get("enum"):
        return schema["enum"][0]

    declared = schema.get("type")
    if isinstance(declared, list):
        declared = next((t for t in declared if t != "null"), declared[0])

    if declared == "object" or (declared is None and "properties" in schema):
        properties: dict[str, Any] = schema.get("properties") or {}
        required = list(schema.get("required") or list(properties.keys()))
        out: dict[str, Any] = {}
        for name in required:
            sub = properties.get(name)
            out[name] = (
                ""
                if sub is None
                else synthesise(sub, path=f"{path}.{name}", depth=depth + 1, root=root, word=word)
            )
        return out
    if declared == "array":
        items = schema.get("items") or {"type": "string"}
        min_items = int(schema.get("minItems") or 0)
        max_items = schema.get("maxItems")
        # One item by default, never more than maxItems (A03-O2: a closed
        # `maxItems: 0` array was answered with one item the contract forbids).
        count = max(min_items, 1)
        if isinstance(max_items, int):
            if max_items < min_items:
                raise SchemaSynthesisError(
                    f"{path}: minItems {min_items} exceeds maxItems {max_items}"
                )
            count = min(count, max_items)
        return [
            synthesise(items, path=f"{path}[{i}]", depth=depth + 1, root=root, word=word)
            for i in range(count)
        ]
    if declared == "integer":
        return int(_numeric_floor(schema))
    if declared == "number":
        return float(_numeric_floor(schema))
    if declared == "boolean":
        return False
    if declared == "null":
        return None
    return _string_for(schema, path, word)
