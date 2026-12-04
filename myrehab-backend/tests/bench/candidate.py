"""Run the CANDIDATE pipeline on the same bench, so the comparison is fair.

Same provider double, same corpus, same evidence source, same registry pool as
`tests/bench/incumbent.py`. The only thing that differs is the pipeline, which
is the point: any difference in the numbers is the architecture.

The policy bundle here is TEST DATA. A real bundle is clinician-approved,
versioned and hashed; this one exists so the deterministic gate has something to
enforce, and it deliberately contains the smallest policy that still exercises
every rule kind.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

BENCH_POLICY_PAYLOAD: dict[str, Any] = {
    "policy_version": "bench-policy/1",
    "effective_date": "2026-01-01",
    "approved_by": "bench fixture, not a clinician",
    "schema_version": "rehab-policy-bundle/1.0.0",
    "provider_privacy_policies": [
        {
            "provider": "bench",
            "allowed_classifications": ["CLINICAL_REQUIRED", "CLINICAL_OPTIONAL"],
            "allow_direct_identifiers": False,
        }
    ],
    "field_classification_map": {
        "diagnosis": "CLINICAL_REQUIRED",
        "medications": "CLINICAL_REQUIRED",
        "name": "DIRECT_IDENTIFIER",
        # The fields layer 1's payload actually carries. The bundle must say
        # the provider may receive them, or nothing is dispatched.
        "case": "CLINICAL_REQUIRED",
        "source_ids": "CLINICAL_OPTIONAL",
        "target_language": "CLINICAL_OPTIONAL",
        "registry_vocabulary": "CLINICAL_OPTIONAL",
        "already_accepted_facts": "CLINICAL_REQUIRED",
    },
    "required_patient_facts": ["index_condition"],  # a fact category code
    "contradiction_policy": {"laterality": "HOLD"},
    "acute_danger_taxonomy": [
        {
            "rule_id": "acute-chest-pain",
            "label": "chest pain at rest",
            "disposition": "BLOCK",
            "uncertain_disposition": "HOLD",
        }
    ],
    "acute_disposition_rules": {
        "REQUIRED_FACT_MISSING": "HOLD",
        "EVIDENCE_NOT_VERIFIED": "HOLD",
        "PRIVACY_FIELD_NOT_ALLOWED": "BLOCK",
    },
}


@dataclass
class CandidateRun:
    case_id: str
    language: str
    case_words: int
    statements: int
    logical_stages: tuple[str, ...]
    physical_calls: int
    per_stage: dict[str, int]
    input_chars: int
    output_ceiling: int
    evidence_retrievals: int
    disposition: str
    failure: str | None
    withheld: int
    repair_used: bool
    wall_seconds: float
    calls: list[dict[str, Any]] = field(default_factory=list)
    prefix: dict[str, Any] = field(default_factory=dict)


async def run_case(
    *,
    case_id: str,
    case_text: str,
    language: str,
    pool_size: int = 24,
    statement_count: int | None = None,
    hooks: dict | None = None,
    label_lines: str,
) -> CandidateRun:
    from tests.bench import candidate_hooks
    from tests.bench.candidate_hooks import HOOKS

    if statement_count is not None:
        # Author exactly as many consequential claims as the incumbent produced
        # for this case, so the verification batching being compared is the same
        # workload rather than a different one.
        candidate_hooks.AUTHORED_STATEMENT_COUNT = int(statement_count)

    word = "alfa" if language in {"en", "uz"} else "алфа"
    provider = SchemaDrivenProvider(hooks={**HOOKS, **(hooks or {})}, word=word)
    evidence = BenchEvidence()
    pipeline = CandidatePipeline(
        llm=provider,
        evidence_retriever=evidence,
        exercise_repo=BenchExerciseRepo(pool=bench_pool(pool_size)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    started = time.monotonic()
    from app.features.plan_generation.domain.patient_label_ambiguity import ambiguous_label_keys

    # Every corpus case opens with a line such as "Patient: male, 67 years old.
    # Right-handed. Retired schoolteacher." Since 3 Oct 2026 admission refuses it
    # until the doctor decides each such line (domain/patient_label_ambiguity.py).
    #   "withhold": LEGACY COMPATIBILITY. The doctor generates without the line,
    #     which sends exactly what main sent (the text after the demographics
    #     withheld); the committed baselines measure this path.
    #   "release": SOURCE PRESERVATION. The doctor confirms the line holds no
    #     identifier and it is sent as written (test_corpus_source_preservation).
    # There is no default: each caller states which contract it measures.
    # The corpus files themselves are never edited. The source id is the one
    # the pipeline uses when no source texts are given: the first of `source_ids`.
    if label_lines not in {"withhold", "release"}:
        raise ValueError(f"label_lines must be 'withhold' or 'release', not {label_lines!r}")
    keys = ambiguous_label_keys({"src-1": case_text})
    outcome = await pipeline.run(
        case_text=case_text,
        target_language=language,
        source_ids=["src-1", "src-2", "src-3"],
        accepted_withheld_label_lines=keys if label_lines == "withhold" else (),
        released_label_lines=keys if label_lines == "release" else (),
    )
    wall = time.monotonic() - started
    rows = [call.as_row() for call in provider.calls]
    return CandidateRun(
        case_id=case_id,
        language=language,
        case_words=len(case_text.split()),
        statements=len((outcome.artifact or {}).get("statements") or []),
        logical_stages=outcome.logical_stages,
        physical_calls=len(rows),
        per_stage={
            stage: sum(1 for call in outcome.calls if call.logical_stage == stage)
            for stage in dict.fromkeys(call.logical_stage for call in outcome.calls)
        },
        input_chars=sum(int(row["input_chars"]) for row in rows),
        output_ceiling=sum(int(row["max_output_tokens"]) for row in rows),
        evidence_retrievals=len(evidence.retrievals),
        disposition=outcome.disposition,
        failure=outcome.failure,
        withheld=len(outcome.withheld_paths),
        repair_used=outcome.repair_used,
        wall_seconds=round(wall, 3),
        calls=rows,
        prefix=provider.cacheable_prefix_blocks(),
    )
