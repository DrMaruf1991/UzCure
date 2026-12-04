"""A stand-in for CandidateOutcome built FROM CandidateOutcome.

Every hand-listed double of this dataclass drifted at least once this week. A
field added to the outcome — `segment_seconds`, `registry_targeting`,
`aborted_attempts`, `evidence_query_audit` — broke every test carrying its own
copy of the field list, and the failure said nothing about the behaviour under
test. The double takes its attributes from the real dataclass, so a new field
arrives with its own default and only a test that cares about it changes.

`physical_calls` is deliberately NOT settable: it is a property computed from
`calls`, and a double that faked it was asserting on a number the real object
derives. `stage_calls()` builds the real StageCalls instead.
"""

from __future__ import annotations

from dataclasses import MISSING, fields
from typing import Any, Sequence

from app.features.plan_generation.application.candidate_pipeline import (
    CandidateOutcome,
    StageCall,
)


def stage_call(stage: str, operation: str | None = None, *, latency_ms: int = 1000, index: int = 0) -> StageCall:
    """One completed provider call, in the shape the pipeline records."""
    return StageCall(
        logical_stage=stage,
        operation=operation or stage,
        physical_index=index,
        input_tokens=100,
        output_tokens=100,
        cached_tokens=0,
        latency_ms=latency_ms,
        model="m",
    )


def three_layer_calls() -> list[StageCall]:
    """The ordinary three, one physical call each."""
    return [
        stage_call("assess_patient_context", index=0),
        stage_call("author_grounded_rehabilitation_plan", index=1),
        stage_call("verify_complete_artifact", index=2),
    ]


def outcome_double(calls: Sequence[StageCall] | None = None, **over: Any) -> CandidateOutcome:
    """A CandidateOutcome with the dataclass's own defaults, overridden per test."""
    values: dict[str, Any] = {}
    for field in fields(CandidateOutcome):
        if field.default is not MISSING:
            values[field.name] = field.default
        elif field.default_factory is not MISSING:  # type: ignore[misc]
            values[field.name] = field.default_factory()  # type: ignore[misc]
        else:
            values[field.name] = None
    values["calls"] = list(calls) if calls is not None else []
    values.update(over)
    return CandidateOutcome(**values)
