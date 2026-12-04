"""Expose the verifier's existing per-claim citation authority in its schema."""

from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from .llm_functions import ARTIFACT_VERIFICATION_SCHEMA


@dataclass(frozen=True)
class VerifierSourceContract:
    schema: dict[str, Any]
    constrained: bool
    unavailable_reason: str | None = None
    enum_values: int = 0
    schema_string_chars: int = 0
    # claim_path -> the one source a localization claim may cite. The wire
    # gives these claims no source to choose (`maxItems: 0`); the server binds
    # this id to the verdict row (`bind_localization_sources`). Empty when the
    # contract is unconstrained: the original schema then lets the verifier
    # cite, and the post-response membership gate judges what it cited.
    bound_sources: Mapping[str, str] = field(default_factory=dict)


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

    Ordinary claims share one branch whose source enum is the run's retained
    authority. A localization claim may rest on its own immutable source only,
    and that source is fully determined by the claim: the wire therefore gives
    every localization claim ONE shared branch with no source to choose
    (`maxItems: 0`) and the server binds the claim's own disclosure_id to its
    verdict (`bind_localization_sources`). A localization claim can never cite
    another disclosure or an ordinary source, and an ordinary claim can never
    cite a disclosure, exactly as with one branch per disclosure, which
    repeated the complete verdict schema twice for every disclosure (20 of a
    median 27,245-character verify schema's branches, staging 2026-10-04).
    Submitted author paths, including parent paths, remain valid. This does
    not impose verdict coverage or replace the post-response membership gate.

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
    ordinary_paths: list[str] = []
    bound: dict[str, str] = {}
    seen: dict[str, str | None] = {}
    if not claims:
        return VerifierSourceContract(baseline, False, "no_submitted_claims")
    for claim in claims:
        path = claim.get("claim_path")
        source = claim.get("disclosure_source")
        if not isinstance(path, str) or not path:
            return VerifierSourceContract(baseline, False, "invalid_submitted_path")
        source_id: str | None = None
        if source:
            source_id = source.get("disclosure_id") if isinstance(source, Mapping) else None
            if not isinstance(source_id, str) or not source_id:
                return VerifierSourceContract(baseline, False, "invalid_disclosure_source")
        if path in seen:
            if seen[path] != source_id:
                return VerifierSourceContract(baseline, False, "ambiguous_claim_source_domain")
            continue
        seen[path] = source_id
        if source_id is None:
            ordinary_paths.append(path)
        else:
            bound[path] = source_id

    item = baseline["properties"]["verdicts"]["items"]
    branches = []
    groups = [
        (paths, localization)
        for paths, localization in ((ordinary_paths, False), (list(bound), True))
        if paths
    ]
    for claim_paths, localization in groups:
        branch = deepcopy(item)
        props = branch["properties"]
        props["claim_path"]["enum"] = claim_paths
        if ordinary and not localization:
            props["source_ids"]["items"]["enum"] = list(ordinary)
        else:
            # Empty enums are invalid JSON Schema; only an empty array is legal.
            # A localization claim's one source is bound by the server.
            props["source_ids"]["maxItems"] = 0
        if coverage_need_ids is None:
            branches.append(branch)
            continue
        # Make the existing runtime coverage invariant expressible BEFORE a
        # paid response. A supported claim needs a real source; refusal may
        # legitimately have none. Localization support describes fidelity,
        # independently of the missing information in the source warning, and
        # its real source is the bound disclosure_id.
        if localization or ordinary:
            supported = deepcopy(branch)
            supported["properties"]["verdict"]["enum"] = ["SUPPORTED"]
            if not localization:
                supported["properties"]["source_ids"]["minItems"] = 1
                supported["properties"]["requirement_state"]["enum"] = ["SUPPORTED"]
            branches.append(supported)
        refused = deepcopy(branch)
        for name in ("verdict", "requirement_state"):
            refused["properties"][name]["enum"] = [
                value for value in refused["properties"][name]["enum"] if value != "SUPPORTED"
            ]
        branches.append(refused)
    schema = deepcopy(baseline)
    schema["properties"]["verdicts"]["items"] = (
        branches[0] if len(branches) == 1 else {"anyOf": branches}
    )
    enums, chars, reason = _schema_limits(schema)
    return VerifierSourceContract(
        baseline if reason else schema, reason is None, reason, enums, chars,
        {} if reason else bound,
    )


def bind_localization_sources(
    verdicts: Iterable[Any], contract: VerifierSourceContract
) -> list[Any]:
    """Copies of the verdict rows with each localization claim's own source bound.

    Only a row that cited nothing or exactly its own source is bound: any other
    citation is left untouched for the post-response membership gate, which
    refuses a SUPPORTED verdict resting on an id outside the claim's domain.
    The provider's raw answer is never mutated.
    """
    rows = []
    for row in verdicts:
        source = (
            contract.bound_sources.get(row.get("claim_path"))
            if isinstance(row, dict) and isinstance(row.get("claim_path"), str)
            else None
        )
        if source is not None and set(row.get("source_ids") or []) <= {source}:
            row = {**row, "source_ids": [source]}
        rows.append(row)
    return rows
