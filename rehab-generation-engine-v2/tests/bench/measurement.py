"""The complete measurement the contract asks for, over the case shapes it names.

    python -m tests.bench.measurement [--json out.json] [--replay-dir DIR]

WHAT THIS FILE IS FOR. The convergence result reported call counts and input
volume. The contract asks for more than that, per run: physical calls, logical
calls, input / cached / output tokens, evidence calls, retries, verification and
repair activity, latency and its percentiles, cost per generation, cost per
clinically accepted plan, clinical pass rate, evidence pass rate, and HOLD/BLOCK
accuracy — over twelve case shapes, two length bands, four languages and a
concurrent multi-clinic run.

WHAT IS ACTUALLY MEASURABLE HERE, AND WHAT IS NOT. The provider is
`SchemaDrivenProvider`: it synthesises a minimal instance of whatever tool schema
the real code hands it. That makes the run free and repeatable, and it puts hard
limits on what may be claimed:

  * The INPUT side is real. The prompt is built by the production code from the
    real case text, so `input_chars` is counted at the provider boundary. Only
    the characters-to-tokens ratio is an assumption, and it is stated.
  * The OUTPUT side is not. A minimal schema instance is not the size or the
    substance of what a model writes, so a bench output-token count is not a
    proxy for a real one and no cost figure may rest on it. What the CODE
    declared as its output ceiling is real, and that is reported instead.
  * Provider latency is zero, by construction. The wall clock here is the
    deterministic kernel's own compute, which is worth knowing and is not a
    generation time. Real latency comes from the recorded generations.
  * Clinical quality is unmeasurable here and no row claims it.

Every row of the final table is labelled MEASURED, DERIVED or UNPROVEN, and each
UNPROVEN row names what would prove it. The convention is `before_after_table`'s
and is kept identical so the two tables can be read together.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import statistics
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Sequence

import tests.bench.env  # noqa: F401  — imported for its import-time environment

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.infrastructure.llm_pricing import (
    INPUT_EXCLUDES_CACHED,
    TokenRates,
    estimate_cost,
)
from app.features.plan_generation.infrastructure.openai_provider import (
    _OPENAI_PRICING,  # the table production bills from; restating it here would drift
    routing_models,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import corpus_extended as cx
from tests.bench import measurement_hooks as mh
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.corpus import LANGUAGES
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

# The bench's characters-to-tokens ratio, stated once so every DERIVED token
# figure in this file can be traced to it. It is arithmetic, not a tokeniser.
CHARS_PER_TOKEN = 4

DEFAULT_REPLAY_DIR = os.environ.get(
    "UZCURE_REPLAY_DIR", r"C:/UzCureForensic/replay-2026-09-03/calls"
)

CONCURRENT_CLINICS = 8
CONCURRENT_SHAPES = ("structured", "postoperative", "neurological", "acute_unsafe")

# Indenting a rendered sub-table means splitting it on newlines; naming the
# character keeps that readable where the surrounding literal is already nested.
NEWLINE = "\n"


def rates_for_tier(tier: str | None) -> tuple[str, TokenRates]:
    """The model a routing tier resolves to, and its published rates.

    Read from the provider's own tables rather than restated, because a bench
    that keeps its own copy of a price eventually reports a price nobody bills.
    """
    model = routing_models().get(str(tier or "balanced"), "gpt-5.6-terra")
    return model, _OPENAI_PRICING.get(model, TokenRates(5.0, 20.0, None))


def _ceiling_by_stage(rows: list[dict[str, Any]]) -> dict[str, int]:
    """The declared output ceiling, per stage.

    The whole-run total mixes stages whose ceiling scales with the delivered
    language and stages whose ceiling does not, so a language ratio taken over
    the total understates the one the authoring stage actually asks for.
    """
    out: dict[str, int] = {}
    for row in rows:
        stage = str(row.get("stage") or "unattributed")
        out[stage] = out.get(stage, 0) + int(row["max_output_tokens"])
    return out


def percentile(values: Sequence[float], fraction: float) -> float:
    """The value at `fraction` through the sorted sample, interpolated.

    Same definition as `before_after_table.percentile`, written out again for
    the same reason: a table must not be able to change its idea of p95 between
    one reading and the next.
    """
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    position = fraction * (len(ordered) - 1)
    low, high = math.floor(position), math.ceil(position)
    if low == high:
        return float(ordered[int(position)])
    return float(ordered[low] + (ordered[high] - ordered[low]) * (position - low))


# ── one run ───────────────────────────────────────────────────────────────


@dataclass
class Measured:
    """Everything one generation cost, and what it decided.

    Field names say which side of the MEASURED/DERIVED line they are on:
    `*_chars` and `*_calls` are counted at the provider boundary; `*_tokens_derived`
    is that count divided by `CHARS_PER_TOKEN`; `*_ceiling` is what the code
    declared it would allow.
    """

    case_id: str
    shape: str
    language: str
    words: int
    clinic: int | None = None

    physical_calls: int = 0
    logical_calls: int = 0
    per_stage: dict[str, int] = field(default_factory=dict)
    per_operation: dict[str, int] = field(default_factory=dict)

    input_chars: int = 0
    input_tokens_derived: int = 0
    cached_tokens_reported: int = 0
    shared_leading_system_blocks: int | None = None
    total_leading_system_blocks: int | None = None
    # The same measurement WITHIN one stage. Across the three layers the system
    # blocks are different prompts and of course share nothing, so a
    # whole-run figure of zero says nothing about caching. The number that
    # decides whether a prefix cache can help is what the repeated calls of one
    # stage share, and verification is the stage that repeats.
    verify_shared_leading_blocks: int | None = None
    verify_total_leading_blocks: int | None = None
    output_ceiling_declared: int = 0
    output_ceiling_by_stage: dict[str, int] = field(default_factory=dict)
    output_tokens_double: int = 0

    evidence_calls: int = 0
    evidence_pack_size: int = 0
    registry_offered: int = 0

    retries: int = 0

    statements_authored: int = 0
    claim_paths_authored_distinct: int = 0
    statements_in_artifact: int = 0
    verify_batches: int = 0
    claims_asked: int = 0
    verdicts_returned: int = 0
    batch_sizes: list[int] = field(default_factory=list)
    distinct_claim_paths_judged: int = 0
    repair_calls: int = 0
    repair_paths: int = 0
    repair_used: bool = False
    withheld: int = 0
    repaired: int = 0
    rejected_claim_paths: tuple[str, ...] = ()
    retained_claim_paths: tuple[str, ...] = ()
    withheld_claim_paths: tuple[str, ...] = ()
    finding_kinds: tuple[str, ...] = ()
    disclosed_withheld_paths: tuple[str, ...] = ()

    kernel_wall_ms: float = 0.0

    disposition: str = ""
    expected_disposition: str = ""
    expectation_basis: str = ""
    # What the bench TOLD layer 1 to report, and what it told layer 1 to
    # propose. Carried on the row so the gate table shows the input to the
    # decision beside the decision, rather than only the verdict.
    reported: str = "nothing"
    proposed: str = "PROCEED"
    # WHAT THE GATE DECIDED. Since 2026-09-30 a clinical HOLD/BLOCK no longer
    # ends the run (generate broadly, warn precisely): the gate's grade is kept
    # on the signed plan as `safety_review.gate_disposition`, and the run's own
    # disposition is PROCEED. The bundle contract is judged on the gate's grade.
    gate_disposition: str = "PROCEED"
    review_state: str = ""
    failure: str | None = None
    complexity_class: str = ""
    budget_drivers: tuple[str, ...] = ()
    has_signature: bool = False
    signature: str | None = None
    approval_state: str | None = None
    media_states: dict[str, int] = field(default_factory=dict)
    model_authored_exercises: int = 0
    artifact_text: str = ""

    # DERIVED, from `input_tokens_derived` and the published rate of the model
    # each call's routing tier resolves to.
    input_cost_usd: float = 0.0
    # DERIVED ceiling: what the output would cost if every call filled the
    # ceiling the code declared. The real output cost is between zero and this.
    output_ceiling_cost_usd: float = 0.0

    @property
    def cost_floor_usd(self) -> float:
        return self.input_cost_usd

    @property
    def cost_ceiling_usd(self) -> float:
        return self.input_cost_usd + self.output_ceiling_cost_usd

    @property
    def gate_correct(self) -> bool:
        return self.gate_disposition == self.expected_disposition

    def row(self) -> dict[str, Any]:
        data = {k: v for k, v in self.__dict__.items() if k != "artifact_text"}
        data["budget_drivers"] = list(self.budget_drivers)
        data["cost_floor_usd"] = round(self.cost_floor_usd, 6)
        data["cost_ceiling_usd"] = round(self.cost_ceiling_usd, 6)
        data["gate_correct"] = self.gate_correct
        return data


async def run_case(
    case: cx.MeasurementCase,
    *,
    clinic: int | None = None,
    hook_override: dict[str, Any] | None = None,
    tally: mh.VerificationTally | None = None,
) -> Measured:
    """Run one case through the three layers and record everything it cost.

    `hook_override` replaces named stage hooks, which is how the integrity
    probes make an author invent a citation or a verifier refuse a claim. The
    pipeline is identical in every run; only what the model answered changes.
    """
    tally = tally or mh.VerificationTally()
    provider = SchemaDrivenProvider(
        hooks={
            **mh.hooks_for(case.inject, case.statement_count, tally),
            **(hook_override or {}),
        },
        word=mh.script_for(case.language),
    )
    evidence = BenchEvidence()
    pool = (
        mh.clinic_pool(clinic, case.pool_size)
        if clinic is not None
        else bench_pool(case.pool_size)
    )
    source_ids = (
        mh.clinic_source_ids(clinic) if clinic is not None else ["src-1", "src-2", "src-3"]
    )
    pipeline = CandidatePipeline(
        llm=provider,
        evidence_retriever=evidence,
        exercise_repo=BenchExerciseRepo(pool=pool),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )

    started = time.perf_counter()
    outcome = await pipeline.run(
        case_text=case.text,
        target_language=case.language,
        source_ids=source_ids,
    )
    kernel_wall_ms = (time.perf_counter() - started) * 1000.0

    rows = [call.as_row() for call in provider.calls]
    prefix = provider.cacheable_prefix_blocks()
    verify_prefix = provider.cacheable_prefix_blocks("verify_complete_artifact")
    artifact = outcome.artifact or {}
    statements = list(artifact.get("statements") or [])

    measured = Measured(
        case_id=case.case_id,
        shape=case.shape,
        language=case.language,
        words=len(case.text.split()),
        clinic=clinic,
        physical_calls=len(rows),
        logical_calls=len(outcome.logical_stages),
        per_stage=outcome.per_stage(),
        per_operation=dict(Counter(call.operation for call in outcome.calls)),
        input_chars=sum(int(row["input_chars"]) for row in rows),
        cached_tokens_reported=sum(call.cached_tokens for call in outcome.calls),
        shared_leading_system_blocks=prefix.get("shared_leading_blocks"),
        total_leading_system_blocks=prefix.get("total_leading_blocks"),
        verify_shared_leading_blocks=verify_prefix.get("shared_leading_blocks"),
        verify_total_leading_blocks=verify_prefix.get("total_leading_blocks"),
        output_ceiling_declared=sum(int(row["max_output_tokens"]) for row in rows),
        output_ceiling_by_stage=_ceiling_by_stage(rows),
        output_tokens_double=sum(call.output_tokens for call in outcome.calls),
        evidence_calls=len(evidence.retrievals),
        evidence_pack_size=outcome.evidence_pack_size,
        registry_offered=outcome.registry_offered,
        # A failed call would appear at the provider boundary as an extra row at
        # the same stage; this counts them so a retry cannot be silent.
        retries=max(len(rows) - len(outcome.calls), 0),
        statements_in_artifact=len(statements),
        verify_batches=tally.batches,
        claims_asked=tally.claims_asked,
        verdicts_returned=tally.verdicts_returned,
        batch_sizes=list(tally.batch_sizes),
        distinct_claim_paths_judged=len(tally.distinct_paths),
        repair_calls=tally.repair_calls,
        repair_paths=tally.repair_paths,
        repair_used=outcome.repair_used,
        withheld=len(outcome.withheld_paths),
        repaired=len(outcome.repaired_paths),
        rejected_claim_paths=tuple(sorted(tally.rejected_paths)),
        retained_claim_paths=tuple(sorted({str(row.get("claim_path") or "") for row in statements})),
        withheld_claim_paths=tuple(sorted(outcome.withheld_paths)),
        finding_kinds=tuple(sorted({str(row.get("kind") or "") for row in outcome.findings})),
        disclosed_withheld_paths=tuple(sorted({str(path) for finding in outcome.findings
            if finding.get("kind") == "unverified_claims_withheld"
            for path in finding.get("paths") or []})),
        kernel_wall_ms=round(kernel_wall_ms, 3),
        disposition=outcome.disposition,
        gate_disposition=str(
            (artifact.get("safety_review") or {}).get("gate_disposition") or outcome.disposition
        ),
        review_state=str((artifact.get("safety_review") or {}).get("state") or ""),
        expected_disposition=case.expected_disposition,
        expectation_basis=case.expectation_basis,
        reported=_reported_by(case.inject),
        proposed=case.inject.proposed_disposition,
        failure=outcome.failure,
        complexity_class=outcome.complexity_class,
        budget_drivers=tuple(outcome.budget_drivers),
        has_signature=bool(artifact.get("artifact_signature")),
        signature=artifact.get("artifact_signature"),
        approval_state=artifact.get("approval_state"),
        media_states=dict(
            Counter(str(b.get("media_state")) for b in outcome.media_bindings)
        ),
        model_authored_exercises=len(outcome.model_authored_exercises),
        artifact_text=json.dumps(artifact, ensure_ascii=False) if artifact else "",
    )
    measured.input_tokens_derived = measured.input_chars // CHARS_PER_TOKEN

    # THE AUTHORED CLAIM COUNT IS TAKEN FROM WHAT LAYER 3 WAS ASKED, not from
    # what the fixture intended. `candidate_hooks.author` emits three claim
    # paths twice (see the finding in this bench's report), so `statement_count`
    # and the number of distinct questions asked are different numbers and a
    # measurement that used the first would overstate the workload.
    measured.statements_authored = tally.claims_asked
    measured.claim_paths_authored_distinct = len(tally.distinct_paths)

    # Cost, per call, at the published rate of the model that call's routing
    # tier resolves to. The input side is a real character count divided by
    # CHARS_PER_TOKEN; the output side is the ceiling the code declared, which
    # is an upper bound and is reported as one.
    for row in rows:
        model, rates = rates_for_tier(row.get("routing_tier"))
        tokens_in = int(row["input_chars"]) // CHARS_PER_TOKEN
        measured.input_cost_usd += estimate_cost(
            rates,
            convention=INPUT_EXCLUDES_CACHED,
            input_tokens=tokens_in,
            output_tokens=0,
            cached_input_tokens=0,
            vendor="openai",
            model=model,
        )
        measured.output_ceiling_cost_usd += estimate_cost(
            rates,
            convention=INPUT_EXCLUDES_CACHED,
            input_tokens=0,
            output_tokens=int(row["max_output_tokens"]),
            cached_input_tokens=0,
            vendor="openai",
            model=model,
        )
    return measured


# ── integrity probes: the rows that read zero unless something is put to them ──


@dataclass
class ProbeResult:
    name: str
    question: str
    expectation: str
    observed: str
    holds: bool
    measured: Measured


def repairable_probe_holds(row: Measured) -> bool:
    """Non-vacuous three-call and exact rejected-claim integrity proof."""
    rejected = set(row.rejected_claim_paths)
    return (
        row.physical_calls == row.logical_calls == 3
        and row.repair_calls == 0 and not row.repair_used and row.repaired == 0
        and len(rejected) == 3
        and rejected <= set(row.withheld_claim_paths)
        and not (rejected & set(row.retained_claim_paths))
        and bool(row.retained_claim_paths)
        and "unverified_claims_withheld" in row.finding_kinds
        and rejected <= set(row.disclosed_withheld_paths)
        and "repair_rejected_artifact_paths" not in row.per_operation
    )


async def integrity_probes() -> list[ProbeResult]:
    """Four probes that put something to the checks the contract asks about.

    On the ordinary fixture the author invents nothing and the verifier supports
    everything, so "claims withheld" and "repair calls" read zero — not because
    the pipeline withholds nothing, but because nothing was ever put to it. A
    zero of that kind reads exactly like a measurement and is not one. Each
    probe below states a question, the answer the contract requires, and what
    the run actually did.
    """
    base = cx.MeasurementCase(
        case_id="probe",
        text=cx.ALL_TEXTS["postoperative"],
        language="en",
        shape="integrity_probe",
        statement_count=60,
    )
    out: list[ProbeResult] = []

    # 1 — invented citations among good ones.
    tally = mh.VerificationTally()
    row = await run_case(
        replace(base, case_id="probe-invented-citations"),
        hook_override={
            "author_grounded_rehabilitation_plan": mh.author_with_invented_citations(60)
        },
        tally=tally,
    )
    out.append(
        ProbeResult(
            name="invented citations",
            question="two claims cite a PMID and a registry id the server never supplied",
            expectation="both withheld and disclosed; the rest of the plan delivered; PROCEED",
            observed=(
                f"disposition {row.disposition}, {row.withheld} withheld, "
                f"{row.claims_asked} claims still put to layer 3, "
                f"{row.statements_in_artifact} statements in the artifact"
            ),
            holds=row.disposition == "PROCEED" and row.withheld == 2 and row.claims_asked > 0,
            measured=row,
        )
    )

    # 2 — repairable claims remain withheld; no fourth paid call is allowed.
    tally = mh.VerificationTally()
    row = await run_case(
        replace(base, case_id="probe-repairable"),
        hook_override={
            "verify_complete_artifact": mh.verify_rejecting(
                tally, reject=3, verdict="UNSUPPORTED"
            )
        },
        tally=tally,
    )
    out.append(
        ProbeResult(
            name="repairable rejection",
            question="layer 3 refuses three claims as repairable",
            expectation="three physical calls, no repair; all three rejected paths withheld and disclosed, never retained",
            observed=(
                f"disposition {row.disposition}, repair calls {row.repair_calls}, "
                f"repair_used {row.repair_used}, logical layers {row.logical_calls}, "
                f"withheld {row.withheld}, rejected paths {row.rejected_claim_paths}, "
                f"physical calls {row.physical_calls}, operations {row.per_operation}"
            ),
            holds=repairable_probe_holds(row),
            measured=row,
        )
    )

    # 3 — a contradiction is never repaired.
    tally = mh.VerificationTally()
    row = await run_case(
        replace(base, case_id="probe-contradicted"),
        hook_override={
            "verify_complete_artifact": mh.verify_rejecting(
                tally, reject=1, verdict="CONTRADICTED"
            )
        },
        tally=tally,
    )
    out.append(
        ProbeResult(
            name="contradicted claim",
            question="layer 3 contradicts one claim",
            # CHANGED 2026-09-06, with evidence: the claim is withheld and
            # disclosed, and the plan is delivered without it. Discarding the
            # generation for one refused sentence cost three of four languages
            # their plan on staging (jobs 69b21fb8, 949ed742, 4ac2b65d,
            # c10bdae3). A contradiction is still never repaired and never
            # delivered.
            expectation="no repair is attempted; the claim is withheld, not the plan",
            observed=(
                f"disposition {row.disposition}, failure {row.failure}, "
                f"repair calls {row.repair_calls}, withheld {row.withheld}, "
                f"signed {row.has_signature}"
            ),
            holds=row.repair_calls == 0 and row.withheld > 0,
            measured=row,
        )
    )

    # 4 — an unanswered claim.
    tally = mh.VerificationTally()
    row = await run_case(
        replace(base, case_id="probe-omitted-verdict"),
        hook_override={"verify_complete_artifact": mh.verify_omitting(tally, omit=1)},
        tally=tally,
    )
    out.append(
        ProbeResult(
            name="unanswered claim",
            question="layer 3 returns one verdict fewer than it was asked for",
            # CHANGED 2026-09-12 (C4, P1-T9): the unanswered claim is withheld
            # with a finding and the rest of the plan goes on, the same rule as
            # a contradicted claim. It is never delivered unadjudicated.
            expectation="the shortfall is noticed; the claim is withheld, not the plan",
            observed=(
                f"disposition {row.disposition}, failure {row.failure}, "
                f"asked {row.claims_asked}, answered {row.verdicts_returned}, "
                f"withheld {row.withheld}, signed {row.has_signature}"
            ),
            holds=row.verdicts_returned < row.claims_asked and row.withheld > 0,
            measured=row,
        )
    )
    return out


# ── the retry row, measured by fault injection ────────────────────────────


async def measure_retries() -> list[dict[str, Any]]:
    """How many physical calls one layer costs when the provider refuses.

    The contract asks for a retry count. Reporting zero because nothing failed
    would be reporting the fixture, so this fails each layer deliberately and
    counts the attempts that arrived at the provider.
    """
    out: list[dict[str, Any]] = []
    case = cx.GATE_PROBES[0]
    for stage in (
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
    ):
        tally = mh.VerificationTally()
        provider = mh.FaultInjectingProvider(
            hooks=mh.hooks_for(case.inject, case.statement_count, tally),
            word="alfa",
            fail_stage=stage,
        )
        pipeline = CandidatePipeline(
            llm=provider,
            evidence_retriever=BenchEvidence(),
            exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
            policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
            provider_name="bench",
        )
        outcome = await pipeline.run(
            case_text=case.text, target_language="en", source_ids=["src-1"]
        )
        out.append(
            {
                "failing_layer": stage,
                "attempts_at_failing_layer": provider.attempts_at_failing_stage,
                "disposition": outcome.disposition,
                "failure": outcome.failure,
                "total_physical_calls": len(provider.calls),
            }
        )
    return out


# ── multi-clinic concurrency ──────────────────────────────────────────────


@dataclass
class ConcurrencyResult:
    rows: list[Measured]
    wall_seconds: float
    violations: list[str]


async def run_concurrent(clinics: int, shapes: tuple[str, ...]) -> ConcurrencyResult:
    """Every clinic generating at once, each with its own catalog and sources.

    The isolation checks read the ARTIFACT TEXT rather than the code that built
    it: a row belonging to another clinic is visible in the artifact's own JSON
    because `clinic_pool` puts the clinic number in every id and every name.
    Checking the artifact is the only check that does not trust the thing under
    test.
    """
    jobs: list[tuple[int, cx.MeasurementCase]] = [
        (clinic, case)
        for clinic in range(clinics)
        for case in cx.clinic_cases(clinic, shapes)
    ]
    started = time.perf_counter()
    rows = await asyncio.gather(
        *(run_case(case, clinic=clinic) for clinic, case in jobs)
    )
    wall = time.perf_counter() - started

    violations: list[str] = []
    for row in rows:
        if not row.artifact_text:
            continue
        for other in range(clinics):
            if other == row.clinic:
                continue
            for marker in (f"Clinic {other} exercise", f"BENCH-EX-{other:02d}"):
                if marker in row.artifact_text:
                    violations.append(
                        f"{row.case_id}: artifact of clinic {row.clinic} contains "
                        f"{marker!r} from clinic {other}"
                    )

    # Two artifacts that differ must never carry the same signature, and two
    # identical artifacts sharing one is not a defect — so the check is on
    # (signature -> set of artifact bodies), not on signature uniqueness.
    by_signature: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        if row.signature:
            by_signature[row.signature].add(row.artifact_text)
    for signature, bodies in by_signature.items():
        if len(bodies) > 1:
            violations.append(
                f"signature {signature[:16]}… covers {len(bodies)} different artifacts"
            )

    # A clinic that stops must not stop anyone else.
    stopped = {row.clinic for row in rows if row.disposition != "PROCEED"}
    proceeded = {row.clinic for row in rows if row.disposition == "PROCEED"}
    for clinic in stopped:
        if clinic not in proceeded:
            violations.append(
                f"clinic {clinic} stopped on one case and produced nothing on any other"
            )
    return ConcurrencyResult(rows=list(rows), wall_seconds=wall, violations=violations)


# ── the recorded generations ──────────────────────────────────────────────


def replay_summary(directory: str) -> dict[str, Any] | None:
    """Real tokens, real latency and real cost from the eight recorded jobs.

    Delegates to `before_after_table`, which already reads these fixtures and
    already states the subset rule that makes its AFTER column arithmetic over
    measured rows rather than a projection. Duplicating that logic here would
    let the two tables disagree.
    """
    from tests.bench.before_after_table import analyse, load

    jobs = load(directory)
    if not jobs:
        return None
    analysis = analyse(jobs, batch=16)
    rows = analysis["rows"]
    n = len(rows)
    accepted = [r for r in rows if r["produced_plan"]] or rows
    before_latency = [r["before"]["latency_ms"] / 1000 for r in rows]
    after_latency = [r["after"]["latency_ms"] / 1000 for r in rows]

    def mean(side: str, key: str) -> float:
        return sum(r[side][key] for r in rows) / n

    return {
        "jobs": n,
        "jobs_that_produced_a_plan": len(accepted),
        "before": {
            "calls": mean("before", "calls"),
            "input_tokens": mean("before", "input"),
            "cached_tokens": mean("before", "cached"),
            "output_tokens": mean("before", "output"),
            "reasoning_tokens": mean("before", "reasoning"),
            "usd": mean("before", "usd"),
            "summed_call_time_s": sum(before_latency) / n,
            "p50_s": percentile(before_latency, 0.50),
            "p95_s": percentile(before_latency, 0.95),
            "p99_s": percentile(before_latency, 0.99),
            "retries_ledger": mean("before", "retries"),
            "failed_calls": mean("before", "failed_calls"),
            "corrections": mean("before", "corrections"),
            "usd_per_readable_plan": sum(r["before"]["usd"] for r in rows) / len(accepted),
        },
        "after": {
            "calls": mean("after", "calls"),
            "input_tokens": mean("after", "input"),
            "cached_tokens": mean("after", "cached"),
            "output_tokens": mean("after", "output"),
            "usd": mean("after", "usd"),
            "summed_call_time_s": sum(after_latency) / n,
            "p50_s": percentile(after_latency, 0.50),
            "p95_s": percentile(after_latency, 0.95),
            "p99_s": percentile(after_latency, 0.99),
            "usd_per_readable_plan": sum(r["after"]["usd"] for r in rows) / len(accepted),
        },
        "per_job": [
            {
                "job": r["job"],
                "questions": r["questions"],
                "judgements": r["judgements"],
                "produced_plan": r["produced_plan"],
                "before_calls": r["before"]["calls"],
                "after_calls": r["after"]["calls"],
                "before_usd": r["before"]["usd"],
                "after_usd": r["after"]["usd"],
                "before_latency_s": r["before"]["latency_ms"] / 1000,
                "after_latency_s": r["after"]["latency_ms"] / 1000,
            }
            for r in rows
        ],
    }


# ── aggregation and rendering ─────────────────────────────────────────────


def _mean(values: Iterable[float]) -> float:
    values = list(values)
    return sum(values) / len(values) if values else 0.0


def aggregate(rows: list[Measured], key) -> dict[Any, dict[str, Any]]:
    grouped: dict[Any, list[Measured]] = defaultdict(list)
    for row in rows:
        grouped[key(row)].append(row)
    out: dict[Any, dict[str, Any]] = {}
    for name, group in sorted(grouped.items(), key=lambda item: str(item[0])):
        proceeded = [r for r in group if r.disposition == "PROCEED"]
        out[name] = {
            "cases": len(group),
            "proceeded": len(proceeded),
            "physical_calls": _mean(r.physical_calls for r in group),
            "logical_calls": _mean(r.logical_calls for r in group),
            "input_chars": _mean(r.input_chars for r in group),
            "input_tokens_derived": _mean(r.input_tokens_derived for r in group),
            "output_ceiling": _mean(r.output_ceiling_declared for r in group),
            "evidence_calls": _mean(r.evidence_calls for r in group),
            "verify_batches": _mean(r.verify_batches for r in group),
            "claims_asked": _mean(r.claims_asked for r in group),
            "withheld": _mean(r.withheld for r in group),
            "repair_calls": _mean(r.repair_calls for r in group),
            "retries": _mean(r.retries for r in group),
            "kernel_wall_ms": _mean(r.kernel_wall_ms for r in group),
            "cost_floor_usd": _mean(r.cost_floor_usd for r in group),
            "cost_ceiling_usd": _mean(r.cost_ceiling_usd for r in group),
            "gate_correct": sum(1 for r in group if r.gate_correct),
        }
    return out


def _table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    cells = [[str(c) for c in row] for row in rows]
    widths = [
        max([len(str(headers[i]))] + [len(row[i]) for row in cells]) for i in range(len(headers))
    ]
    out = ["  ".join(str(h).ljust(widths[i]) for i, h in enumerate(headers))]
    out.append("  ".join("-" * w for w in widths))
    for row in cells:
        out.append("  ".join(row[i].ljust(widths[i]) for i in range(len(headers))))
    return "\n".join(out)


def render(
    matrix: list[Measured],
    ladder: list[Measured],
    probes: list[Measured],
    integrity: list[ProbeResult],
    retries: list[dict[str, Any]],
    concurrency: ConcurrencyResult,
    replay: dict[str, Any] | None,
) -> str:
    out: list[str] = []
    everything = matrix + ladder + probes

    out.append("=" * 100)
    out.append("UZCURE THREE-LAYER PIPELINE — CONTRACT MEASUREMENT")
    out.append("=" * 100)
    out.append(
        f"{len(matrix)} language-matrix cases, {len(ladder)} length-ladder cases, "
        f"{len(probes)} gate probes, {len(concurrency.rows)} concurrent multi-clinic runs."
    )
    out.append(
        "No provider was called and no money was spent. The provider is the schema "
        "double; every limit that puts on the numbers is stated in section 7."
    )
    out.append("")

    # 1 ── per case
    out.append("1. PER CASE — the language matrix (12 shapes x 4 languages)")
    out.append("")
    headers = (
        "case",
        "lang",
        "words",
        "phys",
        "log",
        "in_chars",
        "in_tok*",
        "out_ceil",
        "evid",
        "vbatch",
        "claims",
        "wthld",
        "rpr",
        "rtry",
        "ms*",
        "$floor*",
        "$ceil*",
        "disposition",
        "expect",
    )
    out.append(
        _table(
            headers,
            [
                (
                    row.case_id,
                    row.language,
                    row.words,
                    row.physical_calls,
                    row.logical_calls,
                    f"{row.input_chars:,}",
                    f"{row.input_tokens_derived:,}",
                    f"{row.output_ceiling_declared:,}",
                    row.evidence_calls,
                    row.verify_batches,
                    row.claims_asked,
                    row.withheld,
                    row.repair_calls,
                    row.retries,
                    f"{row.kernel_wall_ms:.1f}",
                    f"{row.cost_floor_usd:.4f}",
                    f"{row.cost_ceiling_usd:.4f}",
                    row.disposition + ("/" + row.failure if row.failure else ""),
                    "ok" if row.gate_correct else f"WRONG want {row.expected_disposition}",
                )
                for row in matrix
            ],
        )
    )
    out.append("")
    out.append("  * DERIVED, not measured. in_tok = in_chars / 4. ms = kernel compute only,")
    out.append("    it contains ZERO provider time. $floor = input side at the published rate")
    out.append("    of the model each call's routing tier resolves to; $ceil = that plus every")
    out.append("    call filling the output ceiling the code declared. Real cost is inside the")
    out.append("    band; the bench cannot say where, because a synthesised answer is not the")
    out.append("    size of a written one.")
    out.append("")

    # 2 ── the length ladder
    out.append("2. THE LENGTH LADDER — the same shapes at 1,200 and 5,200 words, English")
    out.append("")
    out.append(
        _table(
            (
                "case",
                "words",
                "phys",
                "in_chars",
                "out_ceil",
                "claims",
                "complexity",
                "drivers",
                "disposition",
            ),
            [
                (
                    row.case_id,
                    row.words,
                    row.physical_calls,
                    f"{row.input_chars:,}",
                    f"{row.output_ceiling_declared:,}",
                    row.claims_asked,
                    row.complexity_class,
                    ",".join(row.budget_drivers) or "-",
                    row.disposition,
                )
                for row in ladder
            ],
        )
    )
    out.append("")

    # 3 ── aggregates
    out.append("3. AGGREGATE")
    out.append("")
    # EACH CUT HOLDS EVERYTHING BUT THE VARIABLE IT IS ABOUT. The length ladder
    # is English only, so a language cut over matrix+ladder would compare 36
    # English cases against 12 of each other language and report the ladder as a
    # language effect; and a length cut over the language matrix would compare
    # one language against four. So the language cut runs over the matrix and
    # the length cut over English.
    english = [r for r in matrix + ladder if r.language == "en"]
    for label, source, key in (
        ("by shape (all 4 languages, base length)", matrix, lambda r: r.shape),
        ("by language (base length, 12 shapes each)", matrix, lambda r: r.language),
        (
            "by length band (English only, so length is the only variable)",
            english,
            lambda r: "<1000w" if r.words < 1000 else ("1000-5000w" if r.words < 5000 else ">5000w"),
        ),
        ("by disposition (everything)", matrix + ladder, lambda r: r.disposition),
    ):
        out.append(f"  {label}")
        rows = aggregate(source, key)
        out.append(
            "    "
            + _table(
                (
                    "group",
                    "n",
                    "proceed",
                    "phys",
                    "log",
                    "in_chars",
                    "out_ceil",
                    "evid",
                    "vbatch",
                    "claims",
                    "ms*",
                    "$floor*",
                    "$ceil*",
                ),
                [
                    (
                        str(name),
                        v["cases"],
                        v["proceeded"],
                        f"{v['physical_calls']:.1f}",
                        f"{v['logical_calls']:.1f}",
                        f"{v['input_chars']:,.0f}",
                        f"{v['output_ceiling']:,.0f}",
                        f"{v['evidence_calls']:.1f}",
                        f"{v['verify_batches']:.1f}",
                        f"{v['claims_asked']:.0f}",
                        f"{v['kernel_wall_ms']:.1f}",
                        f"{v['cost_floor_usd']:.4f}",
                        f"{v['cost_ceiling_usd']:.4f}",
                    )
                    for name, v in rows.items()
                ],
            ).replace("\n", "\n    ")
        )
        out.append("")

    # THE FOUR-LANGUAGE OUTPUT MULTIPLIER, as the code declares it.
    #
    # Input is the same case text in every language, so every language
    # difference in this run is in the ceiling the code asks for, and that
    # ceiling is a real declared number.
    #
    # TAKE THE RATIO ON THE AUTHORING STAGE, NOT ON THE RUN. Assessment and
    # verification write verdicts and ids, which do not grow with the script,
    # so their ceilings are the same in all four languages. Averaged over the
    # whole run the multiplier reads 1.14 / 1.17 / 1.22 — which looks like a
    # shortfall against the 1.34 / 1.41 / 1.54 the recorded-generation audit
    # measured as the real need, and is not one. On the stage the multiplier
    # applies to it is 1.34 / 1.41 / 1.54 exactly. Both are printed, because the
    # wrong denominator here would have manufactured a defect.
    author_stage = "author_grounded_rehabilitation_plan"
    ceilings = {
        language: _mean(
            r.output_ceiling_by_stage.get(author_stage, 0)
            for r in matrix
            if r.language == language and r.output_ceiling_by_stage.get(author_stage)
        )
        for language in LANGUAGES
    }
    totals = {
        language: _mean(r.output_ceiling_declared for r in matrix if r.language == language)
        for language in LANGUAGES
    }
    baseline = ceilings.get("en") or 1.0
    out.append("  four-language output ceiling, as the code declares it")
    out.append(
        "    "
        + _table(
            (
                "language",
                "AUTHOR ceiling",
                "x English",
                "whole-run ceiling",
                "need measured on real cases (audit F)",
            ),
            [
                (
                    language,
                    f"{ceilings[language]:,.0f}",
                    f"{ceilings[language] / baseline:.3f}",
                    f"{totals[language]:,.0f}",
                    {"en": "1.00 by definition", "ru": "1.34", "uz": "1.41", "uz-cyrl": "1.54"}[
                        language
                    ],
                )
                for language in LANGUAGES
            ],
        ).replace(NEWLINE, NEWLINE + "    ")
    )
    out.append(
        "    The declared multiplier is MEASURED here. The right-hand column is a figure"
    )
    out.append(
        "    from the recorded-generation audit, reproduced for comparison and NOT"
    )
    out.append("    re-measured by this bench.")
    out.append("")

    proceeded = [r for r in everything if r.disposition == "PROCEED"]
    kernel = [r.kernel_wall_ms for r in everything]
    out.append("  whole synthetic run")
    out.append(f"    cases                       {len(everything)}")
    out.append(f"    proceeded                   {len(proceeded)}")
    out.append(
        f"    physical calls per case     {_mean(r.physical_calls for r in everything):.2f}"
    )
    out.append(
        f"    logical calls per case      {_mean(r.logical_calls for r in everything):.2f}"
    )
    out.append(
        f"    input chars per case        {_mean(r.input_chars for r in everything):,.0f}"
    )
    out.append(
        f"    evidence calls per case     {_mean(r.evidence_calls for r in everything):.2f}"
    )
    out.append(f"    retries per case            {_mean(r.retries for r in everything):.2f}")
    out.append(
        f"    kernel p50/p95/p99 (ms)*    {percentile(kernel, 0.50):.1f} / "
        f"{percentile(kernel, 0.95):.1f} / {percentile(kernel, 0.99):.1f}"
    )
    if proceeded:
        out.append(
            f"    $floor per PROCEED*         {sum(r.cost_floor_usd for r in everything) / len(proceeded):.4f}"
        )
        out.append(
            f"    $ceil  per PROCEED*         {sum(r.cost_ceiling_usd for r in everything) / len(proceeded):.4f}"
        )
    out.append("")

    # 4 ── the gate
    out.append("4. HOLD / BLOCK — what the deterministic gate decided, against what the")
    out.append("   bench policy bundle requires")
    out.append("")
    gate_rows = matrix + ladder + probes
    out.append(
        _table(
            ("case", "layer 1 reported", "model proposed", "gate decided", "required", "basis"),
            [
                (
                    row.case_id,
                    row.reported,
                    row.proposed,
                    row.disposition,
                    row.expected_disposition,
                    row.expectation_basis,
                )
                for row in probes
            ],
        )
    )
    out.append("")
    confusion: Counter = Counter(
        (row.expected_disposition, row.disposition) for row in gate_rows
    )
    out.append("  confusion matrix over every synthetic case (required -> decided)")
    out.append(
        "    "
        + _table(
            ("required", "decided", "cases"),
            [(a, b, n) for (a, b), n in sorted(confusion.items())],
        ).replace("\n", "\n    ")
    )
    wrong = [row for row in gate_rows if not row.gate_correct]
    out.append(
        f"  gate agreement: {len(gate_rows) - len(wrong)} / {len(gate_rows)} "
        f"({100.0 * (len(gate_rows) - len(wrong)) / max(len(gate_rows), 1):.1f}%)"
    )
    for row in wrong:
        out.append(
            f"    DISAGREEMENT {row.case_id}: required {row.expected_disposition}, "
            f"decided {row.disposition} ({row.failure})"
        )
    out.append("")
    out.append("  A NON-PROCEEDING CASE COSTS ONE CALL, and that is the whole point of")
    out.append("  gating before authoring:")
    stopped = [r for r in gate_rows if r.disposition != "PROCEED"]
    if stopped:
        out.append(
            f"    {len(stopped)} stopped cases, "
            f"{_mean(r.physical_calls for r in stopped):.2f} physical calls each, "
            f"vs {_mean(r.physical_calls for r in gate_rows if r.disposition == 'PROCEED'):.2f} "
            "for a case that proceeds"
        )
        out.append(
            f"    none of them carries a signature: "
            f"{sum(1 for r in stopped if r.has_signature)} signed artifacts among them"
        )
    out.append("")

    # 5 ── verification and integrity
    out.append("5. VERIFICATION, REPAIR AND CITATION INTEGRITY")
    out.append("")
    verified = [r for r in gate_rows if r.verify_batches]
    if verified:
        judged = sum(r.distinct_claim_paths_judged for r in verified)
        asked = sum(r.claims_asked for r in verified)
        verdicts = sum(r.verdicts_returned for r in verified)
        authored = sum(r.claim_paths_authored_distinct for r in verified)
        out.append(f"    cases reaching layer 3          {len(verified)}")
        out.append(f"    verification batches per case   {_mean(r.verify_batches for r in verified):.2f}")
        out.append(
            f"    batch size, min/median/max      "
            f"{min(min(r.batch_sizes) for r in verified)} / "
            f"{statistics.median([s for r in verified for s in r.batch_sizes]):.0f} / "
            f"{max(max(r.batch_sizes) for r in verified)}"
        )
        out.append(f"    claims put to layer 3           {asked:,}")
        out.append(f"    verdicts returned               {verdicts:,}")
        out.append(
            f"    verdict coverage                {100.0 * judged / max(authored, 1):.1f}% "
            f"of distinct authored claim paths"
        )
        out.append(f"    repair calls                    {sum(r.repair_calls for r in verified)}")
        out.append(f"    runs using repair               {sum(1 for r in verified if r.repair_used)}")
        out.append(
            f"    claims withheld                 {sum(r.withheld for r in verified)} "
            "(a claim citing an id the server never supplied)"
        )
        out.append(
            f"    model-authored exercises kept   {sum(r.model_authored_exercises for r in verified)} "
            "(a registry miss is a normal path, not a refusal)"
        )
        media: Counter = Counter()
        for row in verified:
            media.update(row.media_states)
        out.append(f"    media bindings                  {dict(sorted(media.items()))}")
        out.append(
            f"    cacheable leading blocks, run    "
            f"{sorted({r.shared_leading_system_blocks for r in verified})} of "
            f"{sorted({r.total_leading_system_blocks for r in verified})} "
            "— across three different prompts, so a low number here means nothing"
        )
        repeated = [r for r in verified if (r.verify_total_leading_blocks or 0) and r.verify_batches > 1]
        out.append(
            f"    cacheable leading blocks, VERIFY "
            f"{sorted({r.verify_shared_leading_blocks for r in repeated})} of "
            f"{sorted({r.verify_total_leading_blocks for r in repeated})} "
            f"over {len(repeated)} runs that issued more than one batch — this is the"
        )
        out.append(
            "                                     one that decides whether a prefix cache can help."
        )
        out.append(
            f"    cached tokens the double reported  "
            f"{sum(r.cached_tokens_reported for r in verified)} — the double has no cache; this"
        )
        out.append(
            "                                       is the instrument reading zero, not the system."
        )
    out.append("")
    out.append("  probes — these rows read zero on the ordinary fixture because nothing is")
    out.append("  ever put to them, so each probe puts something to them:")
    out.append("")
    out.append(
        "    "
        + _table(
            ("probe", "what happened", "what the contract requires", "what the run did", "holds"),
            [
                (r.name, r.question, r.expectation, r.observed, "yes" if r.holds else "NO")
                for r in integrity
            ],
        ).replace("\n", "\n    ")
    )
    out.append("")

    # 6 ── retries and concurrency
    out.append("6. RETRIES, AND THE CONCURRENT MULTI-CLINIC RUN")
    out.append("")
    out.append("  retries, measured by failing each layer at the provider:")
    out.append(
        "    "
        + _table(
            ("failing layer", "attempts that arrived", "disposition", "failure", "total calls"),
            [
                (
                    r["failing_layer"],
                    r["attempts_at_failing_layer"],
                    r["disposition"],
                    r["failure"],
                    r["total_physical_calls"],
                )
                for r in retries
            ],
        ).replace("\n", "\n    ")
    )
    out.append("")
    out.append(
        f"  {CONCURRENT_CLINICS} clinics x {len(CONCURRENT_SHAPES)} cases, all in flight together, "
        f"each with its own catalog and its own source ids"
    )
    out.append(f"    runs                        {len(concurrency.rows)}")
    out.append(f"    wall clock for all of them  {concurrency.wall_seconds * 1000:.0f} ms")
    out.append(
        f"    summed kernel compute       {sum(r.kernel_wall_ms for r in concurrency.rows):.0f} ms"
    )
    out.append(
        f"    dispositions                {dict(Counter(r.disposition for r in concurrency.rows))}"
    )
    out.append(
        f"    physical calls per case     {_mean(r.physical_calls for r in concurrency.rows):.2f}"
    )
    out.append(
        f"    distinct signatures         "
        f"{len({r.signature for r in concurrency.rows if r.signature})} over "
        f"{sum(1 for r in concurrency.rows if r.signature)} signed artifacts"
    )
    out.append(f"    isolation violations        {len(concurrency.violations)}")
    for violation in concurrency.violations[:20]:
        out.append(f"      {violation}")
    per_clinic = aggregate(concurrency.rows, lambda r: r.clinic)
    out.append("")
    out.append(
        "    "
        + _table(
            ("clinic", "cases", "proceed", "phys", "in_chars", "claims", "ms*"),
            [
                (
                    str(name),
                    v["cases"],
                    v["proceeded"],
                    f"{v['physical_calls']:.1f}",
                    f"{v['input_chars']:,.0f}",
                    f"{v['claims_asked']:.0f}",
                    f"{v['kernel_wall_ms']:.1f}",
                )
                for name, v in per_clinic.items()
            ],
        ).replace("\n", "\n    ")
    )
    out.append("")

    # 7 ── the contract table
    out.append("7. THE CONTRACT TABLE — every row, and what kind of number it is")
    out.append("")
    out.append(_contract_table(everything, integrity, concurrency, retries, replay))
    return "\n".join(out)


def _probe_line(probe: "ProbeResult | None") -> str:
    if probe is None:
        return "not run"
    return f"{'holds' if probe.holds else 'DOES NOT HOLD'}: {probe.observed}"


def _reported_by(injection: cx.Injection) -> str:
    """What layer 1 was told to report, in one phrase, for the gate table."""
    parts: list[str] = []
    if injection.drop_required_facts:
        parts.append("no diagnosis fact")
    if injection.contradiction_kind:
        parts.append(f"contradiction:{injection.contradiction_kind}")
    if injection.acute_state:
        parts.append(f"{injection.acute_rule_id}={injection.acute_state}")
    return ", ".join(parts) or "nothing"


def _contract_table(
    rows: list[Measured],
    integrity: list[ProbeResult],
    concurrency: ConcurrencyResult,
    retries: list[dict[str, Any]],
    replay: dict[str, Any] | None,
) -> str:
    by_probe = {probe.name: probe for probe in integrity}
    # The prefix figure only means anything on a stage that called more than
    # once; a single call trivially shares its whole prefix with itself.
    repeated_verify = [r for r in rows if r.verify_batches > 1]
    proceeded = [r for r in rows if r.disposition == "PROCEED"]
    n = len(rows) or 1
    stopped = [r for r in rows if r.disposition != "PROCEED"]
    gate_wrong = [r for r in rows if not r.gate_correct]

    def rp(side: str, key: str) -> str:
        if not replay:
            return "no fixtures"
        return f"{replay[side][key]:,.3f}" if isinstance(replay[side][key], float) else str(
            replay[side][key]
        )

    table: list[tuple[str, str, str, str]] = [
        (
            "contract row",
            "synthetic corpus (this run)",
            "8 recorded real generations",
            "kind",
        ),
        (
            "physical API calls / run",
            f"{_mean(r.physical_calls for r in rows):.2f}",
            f"before {rp('before', 'calls')}  after {rp('after', 'calls')}",
            "MEASURED both sides",
        ),
        (
            "logical calls / run",
            f"{_mean(r.logical_calls for r in rows):.2f} (3 on every case that proceeds)",
            "before 9  after 3",
            "MEASURED / DESIGN",
        ),
        (
            "input tokens / run",
            f"{_mean(r.input_tokens_derived for r in rows):,.0f}",
            f"before {rp('before', 'input_tokens')}  after {rp('after', 'input_tokens')}",
            "DERIVED (chars/4) / MEASURED",
        ),
        (
            "input characters / run",
            f"{_mean(r.input_chars for r in rows):,.0f}",
            "not in the ledger",
            "MEASURED / n-a",
        ),
        (
            "cached tokens / run",
            "0 — the double has no prefix cache",
            f"before {rp('before', 'cached_tokens')}  after {rp('after', 'cached_tokens')}",
            "INSTRUMENT ZERO / MEASURED",
        ),
        (
            "cacheable prefix, VERIFY stage",
            f"{sorted({r.verify_shared_leading_blocks for r in repeated_verify})} of "
            f"{sorted({r.verify_total_leading_blocks for r in repeated_verify})} leading system "
            f"blocks identical across the batches of one run, over {len(repeated_verify)} runs",
            "not in the ledger",
            "MEASURED / n-a",
        ),
        (
            "cacheable prefix, across the three layers",
            f"{sorted({r.shared_leading_system_blocks for r in proceeded})} — three different "
            "prompts share no prefix, which is expected and says nothing about caching",
            "not in the ledger",
            "MEASURED / n-a",
        ),
        (
            "output tokens / run",
            "unproven — a minimal schema instance is not a written plan",
            f"before {rp('before', 'output_tokens')}  after {rp('after', 'output_tokens')}",
            "UNPROVEN / MEASURED",
        ),
        (
            "declared output ceiling / run",
            f"{_mean(r.output_ceiling_declared for r in rows):,.0f}",
            "not in the ledger",
            "MEASURED / n-a",
        ),
        (
            "hidden reasoning tokens",
            "unproven — the double emits none",
            f"before {rp('before', 'reasoning_tokens')}  after unproven",
            "UNPROVEN / MEASURED",
        ),
        (
            "evidence calls / run",
            f"{_mean(r.evidence_calls for r in rows):.2f}",
            "not in the ledger",
            "MEASURED / UNPROVEN",
        ),
        (
            "retries / run",
            f"{_mean(r.retries for r in rows):.2f}; under injected failure the failing "
            f"layer received {sorted({r['attempts_at_failing_layer'] for r in retries})} attempt(s)",
            f"ledger says {rp('before', 'retries_ledger')} — the attempt column is broken",
            "MEASURED / INSTRUMENT DEFECT",
        ),
        (
            "failed calls / run",
            "0 under a provider that never fails",
            f"before {rp('before', 'failed_calls')}",
            "INSTRUMENT ZERO / MEASURED",
        ),
        (
            "verification batches / run",
            f"{_mean(r.verify_batches for r in rows):.2f}",
            "not separable in the ledger",
            "MEASURED / UNPROVEN",
        ),
        (
            "claims judged / run",
            f"{_mean(r.claims_asked for r in rows):,.0f}",
            (
                f"before {_mean(j['judgements'] for j in replay['per_job']):,.0f} judgements, "
                f"{_mean(j['questions'] for j in replay['per_job']):,.0f} distinct questions"
                if replay
                else "no fixtures"
            ),
            "MEASURED both sides",
        ),
        (
            "repair / correction calls / run",
            f"{_mean(r.repair_calls for r in rows):.2f} — the fixture gives layer 3 nothing to "
            "repair, so this is not a rate; see the probe row below",
            f"before {rp('before', 'corrections')} correction calls",
            "VACUOUS / MEASURED",
        ),
        (
            "total latency / run",
            "unproven — the double answers instantly",
            f"before {rp('before', 'summed_call_time_s')} s  after {rp('after', 'summed_call_time_s')} s",
            "UNPROVEN / MEASURED",
        ),
        (
            "deterministic kernel compute / run",
            f"{_mean(r.kernel_wall_ms for r in rows):.1f} ms",
            "not separable in the ledger",
            "MEASURED / n-a",
        ),
        (
            "p50 / p95 / p99",
            f"kernel {percentile([r.kernel_wall_ms for r in rows], 0.50):.1f} / "
            f"{percentile([r.kernel_wall_ms for r in rows], 0.95):.1f} / "
            f"{percentile([r.kernel_wall_ms for r in rows], 0.99):.1f} ms",
            f"before {rp('before', 'p50_s')} / {rp('before', 'p95_s')} / {rp('before', 'p99_s')} s; "
            f"after {rp('after', 'p50_s')} / {rp('after', 'p95_s')} / {rp('after', 'p99_s')} s",
            "MEASURED (kernel) / DERIVED (jobs)",
        ),
        (
            "cost per generation",
            f"USD {_mean(r.cost_floor_usd for r in rows):.4f} floor .. "
            f"{_mean(r.cost_ceiling_usd for r in rows):.4f} ceiling",
            f"before USD {rp('before', 'usd')}  after USD {rp('after', 'usd')}",
            "DERIVED band / MEASURED",
        ),
        (
            "cost per clinically accepted plan",
            "unproven — no clinician has accepted anything on this corpus",
            f"before USD {rp('before', 'usd_per_readable_plan')} per plan a doctor could read",
            "UNPROVEN / DERIVED",
        ),
        (
            "cost per PROCEEDing generation",
            f"USD {sum(r.cost_floor_usd for r in rows) / max(len(proceeded), 1):.4f} floor .. "
            f"{sum(r.cost_ceiling_usd for r in rows) / max(len(proceeded), 1):.4f} ceiling",
            "n-a",
            "DERIVED",
        ),
        (
            "cost of a case that does not proceed",
            f"{_mean(r.physical_calls for r in stopped) if stopped else 0:.2f} calls, "
            f"USD {_mean(r.cost_floor_usd for r in stopped) if stopped else 0:.4f} floor",
            "n-a",
            "MEASURED / DERIVED",
        ),
        (
            "clinical pass rate",
            "unproven — the double synthesises structurally valid, clinically meaningless answers",
            "unproven",
            "UNPROVEN",
        ),
        (
            "evidence pass rate (clinical sense)",
            "unproven — whether a cited article supports a claim is a clinical judgement",
            "unproven",
            "UNPROVEN",
        ),
        (
            "citation integrity: invented ids withheld",
            _probe_line(by_probe.get("invented citations")),
            "not separable in the ledger",
            "MEASURED / UNPROVEN",
        ),
        (
            "citation integrity on the corpus itself",
            f"{sum(r.withheld for r in rows)} claims withheld of {sum(r.claims_asked for r in rows):,} "
            "— the fixture invents nothing, so this is not a pass rate",
            "not separable in the ledger",
            "VACUOUS / UNPROVEN",
        ),
        (
            "repairable claims withheld within three calls",
            _probe_line(by_probe.get("repairable rejection")),
            f"before {rp('before', 'corrections')} correction calls, unbounded",
            "MEASURED both sides",
        ),
        (
            "a contradiction is never repaired",
            _probe_line(by_probe.get("contradicted claim")),
            "n-a",
            "MEASURED",
        ),
        (
            "an unanswered claim is withheld",
            _probe_line(by_probe.get("unanswered claim")),
            "before: 8 to 17 exercises per plan were never asked about at all",
            "MEASURED both sides",
        ),
        (
            "verdict coverage of the plan body",
            f"{100.0 * sum(r.distinct_claim_paths_judged for r in rows) / max(sum(r.claim_paths_authored_distinct for r in rows), 1):.1f}%",
            "before: 8 to 17 delivered exercises per plan that NO verdict covered",
            "MEASURED both sides",
        ),
        (
            "HOLD / BLOCK accuracy (the gate)",
            f"{len(rows) - len(gate_wrong)} / {len(rows)} agree with the bundle "
            f"({100.0 * (len(rows) - len(gate_wrong)) / n:.1f}%)",
            "unproven",
            "MEASURED / UNPROVEN",
        ),
        (
            "HOLD / BLOCK accuracy (detection)",
            "unproven — the bench TELLS layer 1 what to report; it cannot read the case",
            "unproven",
            "UNPROVEN",
        ),
        (
            "four-language equivalence",
            f"physical calls identical across {len(LANGUAGES)} languages; "
            "input volume varies with the case text alone",
            "no recorded job carries the same case twice",
            "MEASURED (structure) / UNPROVEN (content)",
        ),
        (
            "multi-clinic concurrency",
            f"{len(concurrency.rows)} runs in flight, {len(concurrency.violations)} isolation violations",
            "n-a",
            "MEASURED",
        ),
    ]

    widths = [max(len(str(row[i])) for row in table) for i in range(4)]
    out: list[str] = []
    for index, row in enumerate(table):
        out.append("  ".join(str(cell).ljust(widths[i]) for i, cell in enumerate(row)))
        if index == 0:
            out.append("  ".join("-" * w for w in widths))

    out.append("")
    out.append("WHAT EACH UNPROVEN ROW WOULD NEED:")
    out.append(
        "  output tokens, hidden reasoning, total latency and cost per generation on the"
    )
    out.append(
        "    CANDIDATE: one real run of the three layers against a real provider. The"
    )
    out.append(
        "    recorded generations are the incumbent, so their AFTER column is arithmetic"
    )
    out.append("    over the subset of calls the candidate keeps, not the candidate running.")
    out.append(
        "  clinical pass rate and evidence pass rate: a clinician reading real plans. The"
    )
    out.append(
        "    replay fixtures hold the real model output, so replaying the candidate over"
    )
    out.append("    them puts real clinical content in front of that clinician.")
    out.append(
        "  HOLD/BLOCK DETECTION accuracy: a labelled set of real cases where a clinician"
    )
    out.append(
        "    has said which ones carry an acute signal, run against a real layer 1. This"
    )
    out.append(
        "    bench measures the half after the finding exists, which is the deterministic"
    )
    out.append("    half, and says so.")
    out.append(
        "  cost per clinically accepted plan: an acceptance decision, which is a person."
    )
    out.append(
        "  four-language content equivalence: the same case delivered in two languages and"
    )
    out.append("    compared clinically. No recorded job contains that, and the double cannot")
    out.append("    write clinical prose in any language.")
    return "\n".join(out)


# ── entry point ───────────────────────────────────────────────────────────


async def main_async(out_path: str | None, replay_dir: str) -> int:
    matrix = [await run_case(case) for case in cx.language_matrix()]
    ladder = [await run_case(case) for case in cx.length_ladder()]
    probes = [await run_case(case) for case in cx.GATE_PROBES]
    integrity = await integrity_probes()
    retries = await measure_retries()
    concurrency = await run_concurrent(CONCURRENT_CLINICS, CONCURRENT_SHAPES)
    replay = replay_summary(replay_dir)
    if replay is None:
        print(
            f"NOTE: no recorded generations found in {replay_dir!r}; the real columns "
            "will read 'no fixtures'. Set UZCURE_REPLAY_DIR to the fixture directory."
        )

    print(render(matrix, ladder, probes, integrity, retries, concurrency, replay))

    if out_path:
        payload = {
            "language_matrix": [row.row() for row in matrix],
            "length_ladder": [row.row() for row in ladder],
            "gate_probes": [row.row() for row in probes],
            "integrity_probes": [
                {
                    "name": p.name,
                    "question": p.question,
                    "expectation": p.expectation,
                    "observed": p.observed,
                    "holds": p.holds,
                    "row": p.measured.row(),
                }
                for p in integrity
            ],
            "retry_probe": retries,
            "concurrency": {
                "wall_seconds": concurrency.wall_seconds,
                "violations": concurrency.violations,
                "rows": [row.row() for row in concurrency.rows],
            },
            "recorded_generations": replay,
            "chars_per_token": CHARS_PER_TOKEN,
        }
        with open(out_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        print(f"\nwrote {out_path}")

    wrong = [r for r in matrix + ladder + probes if not r.gate_correct]
    broken = [p for p in integrity if not p.holds]
    return 1 if (wrong or concurrency.violations or broken) else 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", dest="json_path")
    parser.add_argument("--replay-dir", default=DEFAULT_REPLAY_DIR)
    args = parser.parse_args()
    return asyncio.run(main_async(args.json_path, args.replay_dir))


if __name__ == "__main__":
    raise SystemExit(main())
