"""Gemini needs its own schema dialect — plain JSON Schema is rejected.

THE DEFECT THIS PINS
--------------------
Gemini has NEVER served a single plan-generation call in production (0 rows in
`llm_usage_logs`), and a live head-to-head on 2026-07-26 showed why — every
attempt died before reaching the model:

    ValidationError: 8 validation errors for FunctionDeclaration
      parameters.properties.phases.items.properties.exercises.items.properties.sets.type
      Input should be 'TYPE_...'

`plan_tool_schema()` emits standard JSON Schema:
  * lowercase type names — "string", "integer", "object"
  * NULLABLE FIELDS AS UNIONS — {"type": ["integer", "null"]}

Gemini's FunctionDeclaration accepts neither. Its `Type` enum is
STRING|NUMBER|INTEGER|BOOLEAN|ARRAY|OBJECT (uppercase), it has no union type, and
it expresses optionality with a separate `nullable: true`.

The pre-existing `_strip_unsupported_schema` only DROPPED unknown keys. Dropping
is not translating: it left every `type` untouched, so the declaration could
never validate. A sanitiser that cannot make the payload acceptable is
indistinguishable from no sanitiser at all.

These tests build the real `FunctionDeclaration` locally, so the exact failure is
reproduced without an API call, a key, or a cent of spend.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.llm_functions import plan_tool_schema

genai_types = pytest.importorskip("google.genai.types", reason="google-genai not installed")

from app.features.plan_generation.infrastructure.gemini_provider import (  # noqa: E402
    _to_gemini_schema,
)


def _declaration(schema):
    return genai_types.FunctionDeclaration(
        name="emit_plan",
        description="Emit the rehabilitation plan.",
        parameters=schema,
    )


def test_the_raw_plan_schema_is_rejected_by_gemini():
    """Reproduces the live failure. If this ever stops raising, the SDK changed
    and the translation below should be re-evaluated rather than trusted."""
    with pytest.raises(Exception) as exc:
        _declaration(plan_tool_schema())
    assert "type" in str(exc.value).lower()


def test_the_translated_schema_is_accepted():
    """THE FIX. The same schema, translated, must build a real declaration."""
    decl = _declaration(_to_gemini_schema(plan_tool_schema()))
    assert decl.name == "emit_plan"
    assert decl.parameters is not None


def test_union_nullable_becomes_a_type_plus_nullable_flag():
    """`{"type": ["integer","null"]}` is the exact construct Gemini choked on."""
    out = _to_gemini_schema({"type": ["integer", "null"], "description": "hold"})
    assert out["type"] == "INTEGER"
    assert out["nullable"] is True
    assert out["description"] == "hold"


def test_plain_types_are_uppercased():
    for src, want in [
        ("string", "STRING"),
        ("integer", "INTEGER"),
        ("number", "NUMBER"),
        ("boolean", "BOOLEAN"),
        ("array", "ARRAY"),
        ("object", "OBJECT"),
    ]:
        assert _to_gemini_schema({"type": src})["type"] == want


def test_a_non_null_union_keeps_its_first_type_and_is_not_nullable():
    """Defensive: a union without "null" must not silently become nullable."""
    out = _to_gemini_schema({"type": ["string", "integer"]})
    assert out["type"] == "STRING"
    assert "nullable" not in out


def test_json_schema_key_names_are_renamed_where_gemini_supports_them():
    """Rename rather than drop, so real constraints survive the translation.

    `maxItems` is the exception and is dropped deliberately — the API rejects it
    (see test_max_items_is_never_sent_to_gemini).
    """
    out = _to_gemini_schema(
        {"type": "array", "minItems": 1, "maxItems": 4, "items": {"type": "string"}}
    )
    assert out["min_items"] == 1
    assert "max_items" not in out
    assert out["items"]["type"] == "STRING"


def test_keys_gemini_cannot_accept_are_removed():
    out = _to_gemini_schema(
        {
            "type": "object",
            "additionalProperties": False,
            "$schema": "http://json-schema.org/draft-07/schema#",
            "examples": ["x"],
            "properties": {"a": {"type": "string"}},
            "required": ["a"],
        }
    )
    assert "additionalProperties" not in out
    assert "$schema" not in out
    assert "examples" not in out
    assert out["required"] == ["a"]
    assert out["properties"]["a"]["type"] == "STRING"


def test_translation_reaches_every_level_of_the_real_plan_schema():
    """A translator that stops at depth 2 leaves a landmine deeper in the tree —
    which is precisely where the live error was (phases > exercises > sets)."""
    translated = _to_gemini_schema(plan_tool_schema())

    bad_types = []

    def walk(node, path="$"):
        if isinstance(node, dict):
            t = node.get("type")
            if isinstance(t, list):
                bad_types.append(f"{path}: union {t}")
            elif isinstance(t, str) and t != t.upper():
                bad_types.append(f"{path}: lowercase {t!r}")
            for k, v in node.items():
                walk(v, f"{path}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")

    walk(translated)
    assert bad_types == [], f"untranslated types remain: {bad_types[:5]}"

    # And the specific field named in the production error is correct.
    sets = translated["properties"]["phases"]["items"]["properties"]["exercises"]["items"][
        "properties"
    ]["sets"]
    assert sets["type"] == "INTEGER"
    assert sets["nullable"] is True


def test_max_items_is_never_sent_to_gemini():
    """Bisected against the live API on 2026-07-27.

    Gemini's Schema MODEL accepts `max_items`, so the declaration builds fine
    locally — but the API rejects any request carrying it with a bare
    `400 INVALID_ARGUMENT: Request contains an invalid argument` that names no
    field. Stripping pattern / minimum / maximum / min_items each left it
    rejected; stripping `max_items` alone made it ACCEPTED.

    This is the nastiest shape of incompatibility: it passes every local check
    and fails only in flight, with an error that points at nothing.

    Dropping it costs no safety — `_validate_plan_with_language` re-enforces the
    upper bound on the generated plan, the same contract every provider must
    satisfy.
    """
    translated = _to_gemini_schema(plan_tool_schema())

    offenders = []

    def walk(node, path="$"):
        if isinstance(node, dict):
            for k, v in node.items():
                if k in ("max_items", "maxItems"):
                    offenders.append(f"{path}.{k}")
                walk(v, f"{path}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")

    walk(translated)
    assert offenders == [], f"Gemini rejects max_items; found at {offenders[:3]}"

    # min_items IS accepted and must be preserved — it is a real constraint.
    out = _to_gemini_schema({"type": "array", "minItems": 2, "maxItems": 9})
    assert out["min_items"] == 2
    assert "max_items" not in out
