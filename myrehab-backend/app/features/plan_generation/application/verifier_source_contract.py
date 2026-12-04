"""Expose the verifier's existing per-claim citation authority in its schema."""

from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from .llm_functions import ARTIFACT_VERIFICATION_SCHEMA


@dataclass(frozen=True)
class VerifierSourceContract:
    schema: dict[str, Any]
    constrained: bool
    unavailable_reason: str | None = None
    enum_values: int = 0
    schema_string_chars: int = 0


def _schema_limits(schema: dict[str, Any]) -> tuple[int, int, str | None]:
    """Measure documented strict-schema limits without serializing patient text."""
    enums = chars = properties = 0
    oversized_enum = False

    def visit(node: Any) -> None:
        nonlocal enums, chars, properties, oversized_enum
        if isinstance(node, list):
            for child in node:
                visit(child)
        elif isinstance(node, dict):
            values = node.get("enum", [])
            enums += len(values)
            enum_chars = sum(len(value) for value in values if isinstance(value, str))
            chars += enum_chars
            oversized_enum |= len(values) > 250 and enum_chars > 15_000
            if isinstance(node.get("const"), str):
                chars += len(node["const"])
            for key in ("properties", "$defs", "definitions"):
                names = node.get(key, {})
                chars += sum(len(name) for name in names)
                if key == "properties":
                    properties += len(names)
            for child in node.values():
                visit(child)

    visit(schema)
    reason = (
        "enum_value_limit"
        if enums > 1000
        else "enum_string_limit"
        if oversized_enum
        else "schema_string_limit"
        if chars > 120_000
        else "object_property_limit"
        if properties > 5000
        else None
    )
    return enums, chars, reason


def verifier_source_contract(
    claims: Sequence[Mapping[str, Any]], allowed_source_ids: Iterable[str],
    *, coverage_need_ids: Sequence[str] | None = None,
) -> VerifierSourceContract:
    """Bind each submitted path to precisely its existing runtime source domain.

    Ordinary claims share one branch instead of repeating the full source enum
    for every claim. A localization claim can cite only its own immutable source.
    Submitted author paths, including parent paths, remain valid. This does not
    impose verdict coverage or replace the post-response membership gate.

    Oversized or ambiguous contracts retain the original schema and explicitly
    report constraint unavailability; they do not widen the runtime authority,
    change batching, buy another call, or introduce a new clinical failure.
    The caller must retain the diagnostic and the existing membership gate.
    """
    baseline = deepcopy(ARTIFACT_VERIFICATION_SCHEMA)
    if coverage_need_ids is not None:
        from .recommendation_coverage import coverage_schema
        baseline = coverage_schema(baseline, coverage_need_ids)
    ordinary = tuple(sorted(set(allowed_source_ids)))
    groups: dict[tuple[str, ...], list[str]] = {}
    paths: dict[str, tuple[str, ...]] = {}
    if not claims:
        return VerifierSourceContract(baseline, False, "no_submitted_claims")
    for claim in claims:
        path = claim.get("claim_path")
        source = claim.get("disclosure_source")
        if not isinstance(path, str) or not path:
            return VerifierSourceContract(baseline, False, "invalid_submitted_path")
        if source:
            source_id = source.get("disclosure_id") if isinstance(source, Mapping) else None
            if not isinstance(source_id, str) or not source_id:
                return VerifierSourceContract(baseline, False, "invalid_disclosure_source")
            domain = (source_id,)
        else:
            domain = ordinary
        if path in paths:
            if paths[path] != domain:
                return VerifierSourceContract(baseline, False, "ambiguous_claim_source_domain")
            continue
        paths[path] = domain
        groups.setdefault(domain, []).append(path)

    item = baseline["properties"]["verdicts"]["items"]
    branches = []
    disclosure_paths = {claim["claim_path"] for claim in claims if claim.get("disclosure_source")}
    for domain, claim_paths in groups.items():
        branch = deepcopy(item)
        props = branch["properties"]
        props["claim_path"]["enum"] = claim_paths
        if domain:
            props["source_ids"]["items"]["enum"] = list(domain)
        else:
            # Empty enums are invalid JSON Schema; only an empty array is legal.
            props["source_ids"]["maxItems"] = 0
        if coverage_need_ids is None:
            branches.append(branch)
            continue
        # Make the existing runtime coverage invariant expressible BEFORE a
        # paid response. A supported claim needs a real source; refusal may
        # legitimately have none. Localization support describes fidelity,
        # independently of the missing information in the source warning.
        if domain:
            supported = deepcopy(branch)
            supported["properties"]["verdict"]["enum"] = ["SUPPORTED"]
            supported["properties"]["source_ids"]["minItems"] = 1
            if not all(path in disclosure_paths for path in claim_paths):
                supported["properties"]["requirement_state"]["enum"] = ["SUPPORTED"]
            branches.append(supported)
        refused = deepcopy(branch)
        for field in ("verdict", "requirement_state"):
            refused["properties"][field]["enum"] = [
                value for value in refused["properties"][field]["enum"] if value != "SUPPORTED"
            ]
        branches.append(refused)
    schema = deepcopy(baseline)
    schema["properties"]["verdicts"]["items"] = (
        branches[0] if len(branches) == 1 else {"anyOf": branches}
    )
    enums, chars, reason = _schema_limits(schema)
    return VerifierSourceContract(
        baseline if reason else schema, reason is None, reason, enums, chars
    )
