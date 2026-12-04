"""Two properties the orchestration must hold whatever the case or the clinic.

FIRST: the orchestration holds no clinical content. Reducing model calls must
never be achieved by writing medicine into Python — a diagnosis list, a drug
table, a symptom dictionary, a fixed threshold or a disease-specific template
is clinical policy that no clinician signed and that only an engineer can
change. What those things MEAN lives in the versioned policy bundle; the
judgement lives in the model.

SECOND: two clinics generating at the same time are two separate runs. A
pipeline that shares anything between them — a cached pack, a mutated plan, a
module-level accumulator — leaks one clinic's patient into another's plan. This
suite runs them concurrently and asserts the artifacts stay disjoint.

No test here makes a provider call.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider
from tests.pipeline_source import pipeline_repo_paths

BACKEND = Path(__file__).resolve().parents[2]

# Tokens that would mean medicine had been written into orchestration code.
# Drug names, condition names, a unit that only appears in a threshold.
CLINICAL_TOKENS = (
    "apixaban",
    "heparin",
    "enoxaparin",
    "celecoxib",
    "warfarin",
    "insulin",
    "metformin",
    "aspirin",
    "paracetamol",
    "ibuprofen",
    "stroke",
    "arthroplasty",
    "osteoarthritis",
    "diabetes",
    "hypertension",
    "dystonia",
    "mmHg",
    "mg/kg",
    "bpm",
)

GENERIC_MODULES = (
    *pipeline_repo_paths(),
    "app/features/plan_generation/application/candidate_budget.py",
    "app/features/plan_generation/application/function_router.py",
    "app/features/plan_generation/policy/engine.py",
    "app/features/plan_generation/policy/failure_policy.py",
    "app/features/plan_generation/policy/bundle.py",
)


@pytest.mark.parametrize("module", GENERIC_MODULES)
def test_the_orchestration_holds_no_clinical_content(module):
    source = (BACKEND / module).read_text(encoding="utf-8")
    # Comments are where the measured evidence lives, and that evidence names
    # real cases. The RULE is about code: strip comments and docstrings first.
    code_lines = []
    in_doc = False
    for raw in source.splitlines():
        line = raw.strip()
        if line.startswith(('"""', "'''")) or in_doc:
            quotes = line.count('"""') + line.count("'''")
            if quotes % 2 == 1:
                in_doc = not in_doc
            continue
        if line.startswith("#"):
            continue
        code_lines.append(raw.split("  # ")[0])
    code = "\n".join(code_lines).lower()
    for token in CLINICAL_TOKENS:
        assert token.lower() not in code, f"{token!r} is clinical content inside {module}"


def test_the_budget_decides_from_counts_and_never_from_a_condition():
    """Complexity is how MANY, never which diagnosis."""
    from app.features.plan_generation.application import candidate_budget as cb

    signal = cb.CaseSignal(case_words=1200, medication_count=6, comorbidity_count=4)
    drivers = set(signal.complexity_drivers)
    assert drivers == {"long_case", "polypharmacy", "multimorbidity"}
    # Every driver names a COUNT that crossed a line, not a clinical entity.
    for driver in drivers:
        assert not any(token.lower() in driver.lower() for token in CLINICAL_TOKENS)


# ── two clinics at once ───────────────────────────────────────────────────


def _pipeline(provider, *, pool, evidence):
    return CandidatePipeline(
        llm=provider,
        evidence_retriever=evidence,
        exercise_repo=BenchExerciseRepo(pool=pool),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )


def _tenant_hooks(marker):
    """Hooks whose every answer is stamped with one clinic's marker."""

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        value["facts"][0]["value"] = f"diagnosis recorded at {marker}"
        return value

    def author(req, value):
        value = candidate_hooks.author(req, value)
        for statement in value["statements"]:
            statement["text"] = f"{marker}: {statement['text']}"
        # Goals live per phase in the delivered plan; a top-level `goals` key
        # is outside the schema and refused since full validation (2026-09-05).
        value["plan"]["phases"][0]["goal"] = f"{marker} goal"
        return value

    return {**candidate_hooks.HOOKS, "assess_patient_context": assess, "author_grounded_rehabilitation_plan": author}


@pytest.mark.parametrize("clinics", [2, 8])
def test_clinics_generating_at_the_same_time_do_not_mix(monkeypatch, clinics):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)

    async def run_all():
        async def one(index):
            marker = f"clinic-{index:02d}"
            provider = SchemaDrivenProvider(hooks=_tenant_hooks(marker))
            pipeline = _pipeline(
                provider,
                # Each clinic has its own catalog, so a leaked registry id is
                # visible rather than coincidentally valid.
                pool=[
                    row
                    for row in bench_pool(8 + index)
                    if int(row.exercise_id.rsplit("-", 1)[1]) % (index + 2) == 0
                ]
                or bench_pool(4),
                evidence=BenchEvidence(),
            )
            outcome = await pipeline.run(
                case_text=f"A patient at {marker} after joint surgery, walking with a frame.",
                target_language="en",
                # No inner hyphen: an id like "src-0-1" is read as "src-0" by
                # anything scanning for src-<digits>, and the membership check
                # then correctly refuses an id nobody supplied.
                source_ids=[f"src-{index}01", f"src-{index}02"],
            )
            return marker, outcome

        return await asyncio.gather(*(one(index) for index in range(clinics)))

    results = asyncio.run(run_all())
    assert len(results) == clinics
    for marker, outcome in results:
        assert outcome.disposition == "PROCEED", marker
        blob = json.dumps(outcome.artifact, ensure_ascii=False)
        assert marker in blob, f"{marker} lost its own content"
        for other, _ in results:
            if other != marker:
                assert other not in blob, f"{marker} artifact contains {other}"


def test_concurrent_runs_do_not_share_a_signature(monkeypatch):
    """Two artifacts that differ must not fingerprint the same."""
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)

    async def run_all():
        async def one(marker):
            provider = SchemaDrivenProvider(hooks=_tenant_hooks(marker))
            pipeline = _pipeline(provider, pool=bench_pool(8), evidence=BenchEvidence())
            return await pipeline.run(
                case_text=f"A patient at {marker}, six weeks after surgery.",
                target_language="en",
                source_ids=["src-1"],
            )

        return await asyncio.gather(one("clinic-a"), one("clinic-b"))

    first, second = asyncio.run(run_all())
    assert first.artifact["artifact_signature"] != second.artifact["artifact_signature"]


def test_a_blocked_clinic_does_not_block_the_others(monkeypatch):
    """One clinic holding on an acute finding must not stop anyone else."""
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)

    def alarming(req, value):
        value = candidate_hooks.assess(req, value)
        value["acute_findings"] = [
            {"rule_id": "acute-chest-pain", "state": "PRESENT", "source_ids": ["src-1"]}
        ]
        return value

    async def run_all():
        async def one(marker, hooks):
            pipeline = _pipeline(
                SchemaDrivenProvider(hooks=hooks), pool=bench_pool(8), evidence=BenchEvidence()
            )
            return await pipeline.run(
                case_text=f"A patient at {marker} after surgery, mobilising.",
                target_language="en",
                source_ids=["src-1"],
            )

        return await asyncio.gather(
            one("blocked", {**_tenant_hooks("blocked"), "assess_patient_context": alarming}),
            one("clinic-b", _tenant_hooks("clinic-b")),
            one("clinic-c", _tenant_hooks("clinic-c")),
        )

    blocked, second, third = asyncio.run(run_all())
    # The acute case gets its own review state; the others are untouched by it.
    assert blocked.artifact["safety_review"]["state"] == "ACUTE_ACTIVATION_REVIEW"
    assert second.disposition == "PROCEED"
    assert third.disposition == "PROCEED"
    assert second.artifact["safety_review"]["state"] == "NORMAL"
    assert third.artifact["safety_review"]["state"] == "NORMAL"
