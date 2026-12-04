"""Reversible names for repeated verifier metadata, never clinical values."""
from copy import deepcopy
from dataclasses import replace

VERDICT_WIRE_VERSION = "verdict-field-names/1"
FIELD_NAMES = {
    "claim_path": "p", "verdict": "v", "reason_codes": "r", "source_ids": "s",
    "repairable": "a", "support_in_context": "c", "requirement_state": "n",
    "associated_need_ids": "i", "repair_instruction": "x",
}
WIRE_INSTRUCTION = (
    "Wire serialization only: in each verdict object use these exact short JSON "
    "property names instead of the long names used in the clinical instructions: "
    + "; ".join(f"{short}={long}" for long, short in FIELD_NAMES.items())
    + ". This changes property names only. Keep every claim path, source ID, need ID, "
    "verdict, reason code, value and independently judged claim unchanged. "
    "Do not shorten values or omit any verdict or field. Other objects retain their original keys."
)
_STAGES = {"verify_complete_artifact", "recheck_repaired_artifact_paths"}


class InvalidVerdictWire(ValueError):
    """The provider returned an ambiguous or unrecognized metadata encoding."""


def encoded_schema(schema):
    """Rename only verdict-row keys, preserving every original schema constraint.

    Unknown schema layouts opt out. Never broaden a contract to compress it.
    """
    result = deepcopy(schema)
    try:
        item = result["properties"]["verdicts"]["items"]
    except (KeyError, TypeError):
        return None

    def visit(node):
        if not isinstance(node, dict):
            return False
        branches = node.get("anyOf")
        if isinstance(branches, list):
            if set(node) - {"anyOf", "description", "title"}:
                return False
            return bool(branches) and all(visit(branch) for branch in branches)
        if set(node) - {"type", "properties", "required", "additionalProperties",
                        "description", "title", "minProperties", "maxProperties"}:
            return False
        props = node.get("properties")
        if not isinstance(props, dict) or not {"claim_path", "verdict"} <= props.keys():
            return False
        renamed = {FIELD_NAMES.get(key, key): value for key, value in props.items()}
        if len(renamed) != len(props):
            return False  # A future canonical field collides with a short name.
        node["properties"] = renamed
        if "required" in node:
            node["required"] = [FIELD_NAMES.get(key, key) for key in node["required"]]
        return True

    def has_reference(node):
        if isinstance(node, dict):
            return any(key in node for key in ("$ref", "$dynamicRef")) or any(
                has_reference(value) for value in node.values())
        return isinstance(node, list) and any(has_reference(value) for value in node)

    # A reference may name a renamed property elsewhere. Opt out until its
    # semantics are explicitly supported rather than leave a dangling pointer.
    return result if not has_reference(result) and visit(item) else None


def compact_request(request):
    if request.generation_stage not in _STAGES:
        return request, False
    schema = encoded_schema(request.tool_schema)
    if schema is None:
        return request, False
    routing = getattr(request, "cache_routing_schema", None)
    if isinstance(routing, dict):
        routing = encoded_schema(routing)
        if routing is None:
            return request, False
    return replace(
        request, tool_schema=schema, cache_routing_schema=routing,
        system=[*request.system, {"type": "text", "text": WIRE_INSTRUCTION}],
    ), True


def decode_response(answer):
    """Restore row keys without merging, filling, dropping or judging anything."""
    inverse = {short: long for long, short in FIELD_NAMES.items()}
    rows = answer.get("verdicts")
    if not isinstance(rows, list):
        raise InvalidVerdictWire("Missing verdict rows")
    decoded = []
    for row in rows:
        if not isinstance(row, dict) or any(key in FIELD_NAMES for key in row):
            raise InvalidVerdictWire("Invalid or mixed verdict metadata keys")
        # Unknown fields survive for the unchanged canonical schema validator.
        # No collision can overwrite a known key: long names were refused above.
        decoded.append({inverse.get(key, key): value for key, value in row.items()})
    return {**answer, "verdicts": decoded}
