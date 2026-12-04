"""An LLM error must never silently become permission.

Every way a model call can fail — timing out, returning invalid JSON, omitting
a field, naming an id nobody supplied, leaving a classification unknown, or
skipping a claim the verifier was asked to judge — resolves to HOLD or to a
technical failure. Never to PROCEED.

The failure mode this closes is specific and it is the dangerous one: a `try`
that swallows an exception and continues, so a plan is authored as though the
gate had run. Here, absence of an answer IS an answer, and it is the strict one.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence
from jsonschema import Draft202012Validator


class FailureKind(str, Enum):
    LLM_TIMEOUT = "llm_timeout"
    INVALID_JSON = "invalid_json"
    LOCAL_RUNTIME_FAILURE = "local_runtime_failure"
    MISSING_REQUIRED_FIELDS = "missing_required_fields"
    UNKNOWN_ID_REFERENCED = "unknown_id_referenced"
    UNKNOWN_PRIVACY_CLASSIFICATION = "unknown_privacy_classification"
    ACUTE_RISK_UNRESOLVED = "acute_risk_unresolved"
    VERIFIER_OMITTED_CLAIM = "verifier_omitted_claim"
    # Layer 3 looked at a claim and refused it. Distinct from
    # VERIFIER_OMITTED_CLAIM (it never looked) and from REPAIR_FAILED (a
    # repair was attempted and did not fix it): this is the answer arriving
    # and being CONTRADICTED or a policy violation, which is the gravest
    # thing verification can say and had no name of its own.
    CLAIM_UNVERIFIED = "claim_unverified"
    EVIDENCE_UNAVAILABLE = "evidence_unavailable"
    REPAIR_FAILED = "repair_failed"
    ARTIFACT_LINEAGE_UNAVAILABLE = "artifact_lineage_unavailable"
    POLICY_BUNDLE_UNUSABLE = "policy_bundle_unusable"
    # Layer 2 declined to write a plan (contraindicated, insufficient
    # information, evidence unavailable). That is the author abstaining, which
    # is a clinical review, never an actionable plan with no phases.
    AUTHOR_ABSTAINED = "author_abstained"
    # A clinical fact the policy requires is absent from the case: a HOLD
    # that asks the clinician, not a technical failure wearing its name.
    REQUIRED_FACT_MISSING = "required_fact_missing"
    TECHNICAL_RECOVERY_EXHAUSTED = "technical_recovery_exhausted"
    DISPATCH_UNRESOLVED = "dispatch_unresolved"
    CONTEXT_CAPACITY = "context_capacity"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    OUTPUT_TRUNCATED = "output_truncated"
    # The provider's streamed answer degenerated (an endless whitespace run)
    # and its stream was aborted. A sampling fault of one response, not a
    # statement about the case and not an answer too large for its ceiling.
    DEGENERATE_OUTPUT = "degenerate_output"
    EVIDENCE_SOURCE_UNREACHABLE = "evidence_source_unreachable"
    REGISTRY_SOURCE_UNREACHABLE = "registry_source_unreachable"
    JOB_BUDGET_BOUNDARY = "job_budget_boundary"
    # A-CLIN-2: a proceed or caution plan bound no exercise to the internal
    # registry in some phase, or left an exercise's media_state unstated. A
    # fresh authoring can fix it, so this is technical and retryable, never a
    # deliverable plan.
    REGISTRY_BINDING_MISSING = "registry_binding_missing"
    # A-CLIN-2 fix round 1, ruling 4: the registry offered ZERO exercises for
    # this case at all -- not a phase pruned bare, a catalogue with nothing to
    # bind to. No fresh authoring can bind an exercise the registry never had,
    # so unlike REGISTRY_BINDING_MISSING this is technical and NOT retryable.
    REGISTRY_POOL_EMPTY = "registry_pool_empty"
    # A source still holds a patient-label line the de-identifier cannot split
    # and the doctor did not accept generating without (admission resolves this
    # before a job exists; this is the worker's re-check). Nothing is sent: a
    # retry of the same job changes nothing, a new submission is asked.
    SOURCE_PREPARATION_UNRESOLVED = "source_preparation_unresolved"


# What each failure resolves to (program contract C4). HOLD is a clinical
# question for the doctor, and only three things ask one: an acute or unstable
# condition, a required patient fact the policy names, and the author's own
# clinical abstention. A verification outcome withholds content inside a plan,
# and everything else says the system, not the patient, is the problem.
# Neither is ever PROCEED.
_OUTCOME: dict[FailureKind, str] = {
    FailureKind.LLM_TIMEOUT: "TECHNICAL_FAILURE",
    FailureKind.INVALID_JSON: "TECHNICAL_FAILURE",
    FailureKind.LOCAL_RUNTIME_FAILURE: "TECHNICAL_FAILURE",
    FailureKind.MISSING_REQUIRED_FIELDS: "TECHNICAL_FAILURE",
    # Local full-stack job 54ef0f7f: an invented source id was routed to
    # clinician input. A broken source reference is a model contract failure,
    # not evidence of a patient condition. It still cannot release a plan.
    FailureKind.UNKNOWN_ID_REFERENCED: "TECHNICAL_FAILURE",
    FailureKind.UNKNOWN_PRIVACY_CLASSIFICATION: "TECHNICAL_FAILURE",
    FailureKind.ACUTE_RISK_UNRESOLVED: "HOLD",
    FailureKind.VERIFIER_OMITTED_CLAIM: "TECHNICAL_FAILURE",
    FailureKind.CLAIM_UNVERIFIED: "TECHNICAL_FAILURE",
    FailureKind.EVIDENCE_UNAVAILABLE: "TECHNICAL_FAILURE",
    FailureKind.REPAIR_FAILED: "TECHNICAL_FAILURE",
    FailureKind.ARTIFACT_LINEAGE_UNAVAILABLE: "TECHNICAL_FAILURE",
    FailureKind.POLICY_BUNDLE_UNUSABLE: "TECHNICAL_FAILURE",
    FailureKind.AUTHOR_ABSTAINED: "HOLD",
    FailureKind.REQUIRED_FACT_MISSING: "HOLD",
    FailureKind.TECHNICAL_RECOVERY_EXHAUSTED: "TECHNICAL_FAILURE",
    FailureKind.DISPATCH_UNRESOLVED: "TECHNICAL_FAILURE",
    FailureKind.CONTEXT_CAPACITY: "TECHNICAL_FAILURE",
    FailureKind.PROVIDER_UNAVAILABLE: "TECHNICAL_FAILURE",
    FailureKind.OUTPUT_TRUNCATED: "TECHNICAL_FAILURE",
    FailureKind.DEGENERATE_OUTPUT: "TECHNICAL_FAILURE",
    FailureKind.EVIDENCE_SOURCE_UNREACHABLE: "TECHNICAL_FAILURE",
    FailureKind.REGISTRY_SOURCE_UNREACHABLE: "TECHNICAL_FAILURE",
    FailureKind.JOB_BUDGET_BOUNDARY: "TECHNICAL_FAILURE",
    FailureKind.REGISTRY_BINDING_MISSING: "TECHNICAL_FAILURE",
    FailureKind.REGISTRY_POOL_EMPTY: "TECHNICAL_FAILURE",
    FailureKind.SOURCE_PREPARATION_UNRESOLVED: "TECHNICAL_FAILURE",
}


@dataclass(frozen=True)
class FailureDecision:
    kind: FailureKind
    outcome: str
    detail: str

    @property
    def proceeds(self) -> bool:
        """Always False. Kept explicit so a caller cannot read it as a maybe."""
        return False

    def as_dict(self) -> dict[str, Any]:
        return {"kind": self.kind.value, "outcome": self.outcome, "detail": self.detail}


def decide(kind: FailureKind, detail: str = "") -> FailureDecision:
    return FailureDecision(kind=kind, outcome=_OUTCOME[kind], detail=detail)


def outcome_for(kind: FailureKind) -> str:
    return _OUTCOME[kind]


def every_failure_is_hold_or_technical() -> bool:
    """The invariant, as a function so a test can assert it directly."""
    return all(outcome in {"HOLD", "TECHNICAL_FAILURE"} for outcome in _OUTCOME.values())


# ── the specific checks the server runs on model output ───────────────────


def missing_schema_fields(payload: Mapping[str, Any], schema: Mapping[str, Any]) -> list[str]:
    """Required top-level fields the payload did not carry."""
    required = list(schema.get("required") or [])
    return [name for name in required if name not in (payload or {})]


def schema_violations(payload: Mapping[str, Any], schema: Mapping[str, Any]) -> list[str]:
    """Every way the payload disagrees with the schema, as the validator sees it.

    "Schema validation" used to mean the required top-level keys were present.
    A wrong contract enum, a fact with no `presence`, `data_quality: null` all
    passed (Codex finding 5, 2026-09-05). The provider boundary is supposed to
    enforce the tool schema, and the server must not depend on a provider
    having done its job — so the whole schema is checked here, recursively.
    """
    validator = Draft202012Validator(dict(schema))
    return [
        f"{'/'.join(str(p) for p in error.absolute_path) or '$'}: {error.message}"[:200]
        for error in sorted(validator.iter_errors(payload), key=lambda e: list(e.absolute_path))
    ]


def unknown_ids_referenced(referenced: Iterable[str], supplied: Iterable[str]) -> list[str]:
    """Ids the model named that the server never supplied."""
    allowed = {str(s).strip() for s in supplied or () if str(s or "").strip()}
    return sorted(
        {
            str(r).strip()
            for r in referenced or ()
            if str(r or "").strip() and str(r).strip() not in allowed
        }
    )


def verifier_omissions(
    submitted_claim_paths: Sequence[str], verdicts: Iterable[Mapping[str, Any]]
) -> list[str]:
    """Claims the adjudicator was asked about and did not answer.

    Cardinality is the whole point of an independent verifier: a claim with no
    verdict is not a passing claim, and accepting a short answer would let the
    plan through on silence.
    """
    answered = {str((row or {}).get("claim_path") or "").strip() for row in verdicts or ()}
    return [path for path in submitted_claim_paths if str(path).strip() not in answered]


def assess_model_output(
    *,
    payload: Mapping[str, Any] | None,
    schema: Mapping[str, Any],
    referenced_ids: Iterable[str] = (),
    supplied_ids: Iterable[str] = (),
    submitted_claim_paths: Sequence[str] = (),
    verdicts: Iterable[Mapping[str, Any]] = (),
    classifications: Iterable[Mapping[str, Any]] = (),
    timed_out: bool = False,
) -> FailureDecision | None:
    """The first failure this output carries, or None when it is usable."""
    if timed_out:
        return decide(FailureKind.LLM_TIMEOUT, "the call exceeded its deadline")
    if payload is None:
        return decide(FailureKind.INVALID_JSON, "no structured output was returned")
    violations = schema_violations(payload, schema)
    if violations:
        return decide(
            FailureKind.MISSING_REQUIRED_FIELDS,
            f"{len(violations)} schema violation(s): {violations[:4]}",
        )
    unknown = unknown_ids_referenced(referenced_ids, supplied_ids)
    if unknown:
        return decide(FailureKind.UNKNOWN_ID_REFERENCED, f"id(s) never supplied: {unknown[:6]}")
    for row in classifications or ():
        if str((row or {}).get("classification") or "") == "UNKNOWN_CLASSIFICATION":
            return decide(
                FailureKind.UNKNOWN_PRIVACY_CLASSIFICATION,
                f"field {str((row or {}).get('field') or '?')!r} was not classified",
            )
    omitted = verifier_omissions(submitted_claim_paths, verdicts)
    if omitted:
        return decide(
            FailureKind.VERIFIER_OMITTED_CLAIM,
            f"{len(omitted)} claim(s) received no verdict: {omitted[:6]}",
        )
    return None
