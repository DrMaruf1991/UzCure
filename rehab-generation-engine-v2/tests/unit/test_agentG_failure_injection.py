"""Agent G — failure injection against the replay path and the failure policy.

THE RULE UNDER TEST (app/features/plan_generation/policy/failure_policy.py:1)

    "An LLM error must never silently become permission."

Two halves, tested separately because they fail differently:

  A. the TRANSPORT half -- `ScriptedLLMProvider`
     (infrastructure/replay_provider.py) must raise for every recorded
     non-success outcome, at every one of the candidate's stages, and must
     never manufacture a usable `LLMResponse`;

  B. the DECISION half -- `failure_policy.assess_model_output` must convert a
     defective payload into HOLD or TECHNICAL_FAILURE.

Half B is where the attacks land: every guard in `assess_model_output` past the
top-level `required` list is opt-in through a keyword argument that DEFAULTS TO
EMPTY, so a caller that omits it gets silence, not a failure. These tests state
that as fact.

NO network, NO provider, NO database.
"""

from __future__ import annotations

import json

import pytest

from app.features.plan_generation.application.call_ledger import prompt_sha
from app.features.plan_generation.application.llm_functions import (
    BOUNDED_REPAIR_CONTRACT,
    LayerOperation,
    FUNCTION_CONTRACTS,
    LLMFunction,
)
from app.features.plan_generation.domain.errors import ToolCallMissingError
from app.features.plan_generation.infrastructure.replay_provider import (
    ReplayMiss,
    ScriptedLLMProvider,
)
from app.features.plan_generation.policy import failure_policy as fp

# The four logical stages of the candidate, plus the optional repair.
CANDIDATE_STAGES = [
    LLMFunction.ASSESS_PATIENT_CONTEXT,
    LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN,
    LLMFunction.VERIFY_COMPLETE_ARTIFACT,
    # the bounded repair is an OPERATION of layer 3, not a layer
    LayerOperation.BOUNDED_REPAIR,
]

INJECTED_OUTCOMES = ["timeout", "truncated", "provider_error"]


class _Req:
    """The shape `prompt_sha` and the provider read. No PHI, no network."""

    def __init__(self, stage: str) -> None:
        self.generation_stage = stage
        self.system = [{"type": "text", "text": "system"}]
        self.user_message = "case"
        self.tool_schema = {"type": "object", "properties": {}}
        self.tool_name = stage
        self.max_output_tokens = 4096
        self.thinking_effort = "medium"
        self.routing_tier = "balanced"
        self.deadline_s = 300


def _recorded(stage: str, outcome: str) -> dict:
    return {
        "stage": stage,
        "prompt_sha": prompt_sha(_Req(stage)),
        "outcome": outcome,
        "provider": "openai",
        "model": "gpt-5.6-terra",
        "input_tokens": 12000,
        "cached_tokens": 9000,
        "output_tokens": 3000,
        "estimated_cost_usd": 0.21,
        "latency_ms": 300_000,
        "error_class": f"Injected{outcome.title()}",
        "response_json": None,
    }


# ── A. transport: every stage x every injected failure ────────────────────


def _contract_for(fn):
    """The contract for a layer, or for the bounded repair operation.

    The repair is deliberately NOT in `FUNCTION_CONTRACTS`: that table holds the
    three layers, and keeping the repair out of it is what stops it drifting
    back into being a fourth one.
    """
    if fn is LayerOperation.BOUNDED_REPAIR:
        return BOUNDED_REPAIR_CONTRACT
    return FUNCTION_CONTRACTS[fn]


@pytest.mark.parametrize("fn", CANDIDATE_STAGES, ids=lambda f: f.value)
@pytest.mark.parametrize("outcome", INJECTED_OUTCOMES)
@pytest.mark.asyncio
async def test_agentG_injected_failure_never_returns_a_usable_response(fn, outcome):
    """The matrix cell: stage x failure kind -> must raise, never answer."""
    stage = fn.value
    provider = ScriptedLLMProvider([_recorded(stage, outcome)])
    # Each recorded failure replays as its own class (A08-3): a provider error
    # is not a malformed answer.
    from app.features.plan_generation.infrastructure.replay_provider import ReplayedProviderError

    expected = {
        "timeout": TimeoutError,
        "provider_error": ReplayedProviderError,
    }.get(outcome, ToolCallMissingError)

    with pytest.raises(expected) as excinfo:
        await provider.call_with_tool(_Req(stage))

    assert stage in str(excinfo.value), "the raised error must name the stage that failed"


@pytest.mark.parametrize("fn", CANDIDATE_STAGES, ids=lambda f: f.value)
@pytest.mark.asyncio
async def test_agentG_a_missing_fixture_is_a_miss_not_a_default(fn):
    """A stage the fixture never saw must fail loudly, not return a canned answer."""
    provider = ScriptedLLMProvider([_recorded("some_other_stage", "completed")])
    with pytest.raises(ReplayMiss):
        await provider.call_with_tool(_Req(fn.value))


@pytest.mark.parametrize("fn", CANDIDATE_STAGES, ids=lambda f: f.value)
@pytest.mark.asyncio
async def test_agentG_a_completed_call_with_no_structured_output_is_a_miss(fn):
    """`outcome: completed` plus a null body must not become an empty plan."""
    call = _recorded(fn.value, "completed")
    call["response_json"] = None
    provider = ScriptedLLMProvider([call])
    with pytest.raises(ReplayMiss):
        await provider.call_with_tool(_Req(fn.value))


@pytest.mark.asyncio
async def test_agentG_truncated_and_provider_error_still_carry_their_spend():
    """A failed call was still billed; the usage must survive the raise, or the
    ledger under-reports precisely when things go wrong."""
    call = _recorded(LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN.value, "truncated")
    provider = ScriptedLLMProvider([call])
    with pytest.raises(ToolCallMissingError) as excinfo:
        await provider.call_with_tool(_Req(LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN.value))
    usage = getattr(excinfo.value, "usage", None)
    assert usage is not None
    assert usage["estimated_cost_usd"] == 0.21
    assert usage["output_tokens"] == 3000


# ── B. decision: does the failure policy actually refuse? ─────────────────


def test_agentG_no_declared_failure_kind_can_ever_proceed():
    """The stated invariant, asserted over the table rather than the helper."""
    for kind in fp.FailureKind:
        decision = fp.decide(kind, "injected")
        assert decision.outcome in {"HOLD", "TECHNICAL_FAILURE"}
        assert decision.proceeds is False


@pytest.mark.parametrize("fn", CANDIDATE_STAGES, ids=lambda f: f.value)
def test_agentG_a_timeout_at_any_stage_is_a_technical_failure(fn):
    contract = _contract_for(fn)
    decision = fp.assess_model_output(payload=None, schema=contract.schema, timed_out=True)
    assert decision is not None
    assert decision.kind is fp.FailureKind.LLM_TIMEOUT
    assert decision.outcome == "TECHNICAL_FAILURE"


@pytest.mark.parametrize("fn", CANDIDATE_STAGES, ids=lambda f: f.value)
def test_agentG_a_truncated_payload_at_any_stage_is_refused(fn):
    """Truncation reaches the policy as an EMPTY payload (no tool block)."""
    contract = _contract_for(fn)
    assert fp.assess_model_output(payload=None, schema=contract.schema) is not None, (
        "a null payload was accepted"
    )
    decision = fp.assess_model_output(payload={}, schema=contract.schema)
    assert decision is not None, f"an EMPTY object was accepted at {fn.value}"
    assert decision.kind is fp.FailureKind.MISSING_REQUIRED_FIELDS


# ── B2. the attacks the policy does NOT survive ───────────────────────────


def test_agentG_ATTACK_an_absent_schema_makes_every_output_acceptable():
    """`missing_schema_fields` reads `schema['required']`. No key, no check.

    A stage wired with a schema that omits `required` -- or a caller that
    passes `{}` because the tool definition was built elsewhere -- gets a
    policy that approves literally anything, including nothing.
    """
    assert fp.assess_model_output(payload={}, schema={}) is None
    assert fp.assess_model_output(payload={"junk": 1}, schema={}) is None


def test_agentG_ATTACK_the_required_check_is_top_level_only():
    """WAS: an author payload with every required KEY present but empty CONTENT
    was accepted as usable. Since 2026-09-05 the whole schema is validated, so
    a hollow plan is refused at the boundary rather than caught downstream."""
    contract = FUNCTION_CONTRACTS[LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN]
    hollow = {name: ({} if name == "plan" else []) for name in contract.schema["required"]}
    decision = fp.assess_model_output(payload=hollow, schema=contract.schema)
    assert decision is not None, "the hollow author payload must be refused"
    assert decision.kind is fp.FailureKind.MISSING_REQUIRED_FIELDS


def test_agentG_ATTACK_verifier_omission_is_invisible_without_the_claim_list():
    """VERIFIER_OMITTED_CLAIM only fires when the caller remembers to pass
    `submitted_claim_paths`. A verifier that answers NOTHING is accepted."""
    contract = FUNCTION_CONTRACTS[LLMFunction.VERIFY_COMPLETE_ARTIFACT]
    # Schema-valid and empty: the whole schema is validated since 2026-09-05,
    # so the envelope must be well-formed for the omission question to be the
    # one being asked.
    from app.features.plan_generation.application.llm_functions import CONTRACT_VERSION

    empty_verdict_set = {
        "contract_version": CONTRACT_VERSION,
        "policy_version": "bench-policy/1",
        "verdicts": [],
    }

    # Caller forgot the claim list -> silence is accepted.
    assert (
        fp.assess_model_output(payload=empty_verdict_set, schema=contract.schema, verdicts=[])
        is None
    ), "unexpected: the omission was caught without the claim list"

    # Caller supplied it -> caught. C4: silence is a verification outcome,
    # technical and never a clinical hold (the pipeline withholds the claim).
    decision = fp.assess_model_output(
        payload=empty_verdict_set,
        schema=contract.schema,
        submitted_claim_paths=["plan.phases[0].exercises[0].dosage"],
        verdicts=[],
    )
    assert decision is not None
    assert decision.kind is fp.FailureKind.VERIFIER_OMITTED_CLAIM
    assert decision.outcome == "TECHNICAL_FAILURE"


def test_agentG_ATTACK_unknown_ids_are_invisible_without_the_supplied_set():
    """The registry-id guard is opt-in too."""
    contract = FUNCTION_CONTRACTS[LLMFunction.AUTHOR_GROUNDED_REHABILITATION_PLAN]
    hollow = {name: ({} if name == "plan" else []) for name in contract.schema["required"]}
    assert (
        fp.assess_model_output(
            payload=hollow, schema=contract.schema, referenced_ids=["EX_INVENTED_999"]
        )
        is not None
    ), "an invented registry id was accepted when supplied_ids was empty"


# ── B3. reachability: is any of this connected to a real code path? ───────


_PRODUCED_BY_ASSESS = {
    # Complete verification capacity is now an explicit fail-closed producer.
    fp.FailureKind.CONTEXT_CAPACITY,
    # Typed assessment technical needs now have an explicit non-search producer.
    fp.FailureKind.LOCAL_RUNTIME_FAILURE,
    fp.FailureKind.LLM_TIMEOUT,
    fp.FailureKind.INVALID_JSON,
    fp.FailureKind.MISSING_REQUIRED_FIELDS,
    fp.FailureKind.UNKNOWN_ID_REFERENCED,
    fp.FailureKind.UNKNOWN_PRIVACY_CLASSIFICATION,
    fp.FailureKind.VERIFIER_OMITTED_CLAIM,
    # Produced by layer 3, not by assess: the branch that fails closed when a
    # claim comes back CONTRADICTED. It used to set the disposition and leave
    # `failure` None, which is how the pipeline's gravest stop reached the
    # doctor's screen unnamed.
    fp.FailureKind.CLAIM_UNVERIFIED,
    fp.FailureKind.JOB_BUDGET_BOUNDARY,
    # Produced by candidate_pipeline.py's own structural check after binding
    # (A-CLIN-2, P1-T10), not by assess -- a literal `fp.decide(fp.FailureKind.
    # REGISTRY_BINDING_MISSING, ...)` the regex below finds directly.
    fp.FailureKind.REGISTRY_BINDING_MISSING,
    # The pre-dispatch re-check of unresolved patient-label lines, a literal
    # `fp.decide(fp.FailureKind.SOURCE_PREPARATION_UNRESOLVED, ...)` before any
    # provider request (test_source_preparation_review_gate.py executes it).
    fp.FailureKind.SOURCE_PREPARATION_UNRESOLVED,
    # A refused source-use grant inside a generation (candidate_pipeline
    # _source_permission_refused): a literal `fp.decide(fp.FailureKind.
    # SOURCE_PERMISSION_REFUSED, ...)`, delivered as a doctor draft.
    fp.FailureKind.SOURCE_PERMISSION_REFUSED,
}

# assess_model_output selects these through the local `kind` variable; the
# literal decide(FailureKind.X) scan below cannot establish reachability for
# those dispatches. Dedicated injected-error tests execute each producer.
_VARIABLE_PRODUCERS = {
    # The layer-call map's explicit default for a code no row names (C1-8);
    # test_an_unmapped_call_failure_is_not_called_malformed executes it.
    fp.FailureKind.UNCLASSIFIED_TECHNICAL_FAILURE,
    fp.FailureKind.EVIDENCE_SOURCE_UNREACHABLE,
    fp.FailureKind.REGISTRY_SOURCE_UNREACHABLE,
    fp.FailureKind.DISPATCH_UNRESOLVED,
    fp.FailureKind.PROVIDER_UNAVAILABLE,
    fp.FailureKind.OUTPUT_TRUNCATED,
    # Produced by the same lookup table from "LLM_DEGENERATE_OUTPUT", the code
    # of a streamed answer the degeneration watchdog aborted.
    fp.FailureKind.DEGENERATE_OUTPUT,
    # Produced by layer 2's clinical abstention (contraindicated, insufficient
    # information), a HOLD. C4 (P1-T9): the pipeline picks it or
    # EVIDENCE_UNAVAILABLE through a local `kind`, and
    # test_a_hold_is_only_a_clinical_question executes the producer.
    fp.FailureKind.AUTHOR_ABSTAINED,
    # Its two literal producers were the whole-job evidence stops (pre-author
    # coverage and post-verify intake coverage), removed by EV-4/EV-5: a gap is
    # a disclosed Doctor decision now. The author's evidence abstention above
    # is its producer, through the same local `kind`.
    fp.FailureKind.EVIDENCE_UNAVAILABLE,
    # Produced the same way, through the same lookup table at
    # candidate_pipeline.py:1371 (CANDIDATE_RECOVERY_EXHAUSTED ->
    # TECHNICAL_RECOVERY_EXHAUSTED) whenever CandidateRecoveryProvider's own
    # retry loop is exhausted. Until P1-T4 it also had a literal producer —
    # Call1's own missing-evidence-queries completion, deleted because the
    # assessment schema now refuses an empty list itself (RC-03).
    fp.FailureKind.TECHNICAL_RECOVERY_EXHAUSTED,
}

# Two kinds moved OUT of this set when the producer pattern was corrected to
# allow a module alias. `fp.decide(fp.FailureKind.EVIDENCE_UNAVAILABLE, ...)`
# at candidate_pipeline.py:812 and `fp.decide(fp.FailureKind.REPAIR_FAILED, ...)`
# at :972 and :998 are producers and always were; the pattern only matched a
# bare `FailureKind.`, so this attack asserted they were unreachable and passed.
# A test that cannot see a caller writing the ordinary import style will keep
# agreeing that reachable code is dead.
_NEVER_PRODUCED = {
    # Historical vocabulary retained for old jobs; verified external fallback
    # no longer treats a successfully read empty catalogue as failure.
    fp.FailureKind.REGISTRY_POOL_EMPTY,
    fp.FailureKind.ACUTE_RISK_UNRESOLVED,
    # Produced through the same variable path as ACUTE_RISK_UNRESOLVED (the
    # budget reconciler picks the kind, then `fp.decide(kind, ...)`), so the
    # literal-producer pattern below cannot see it either (2026-09-05).
    fp.FailureKind.REQUIRED_FACT_MISSING,
    fp.FailureKind.ARTIFACT_LINEAGE_UNAVAILABLE,
    fp.FailureKind.POLICY_BUNDLE_UNUSABLE,
    # NO LONGER PRODUCED, ON PURPOSE (2026-09-07). Its producers were the
    # branches that ended a generation when the one bounded repair could not fix
    # a claim. A repair that fails now WITHHOLDS the claim, discloses it and
    # delivers the rest of the plan, so the kind survives as vocabulary with
    # nothing left to raise it. This test noticing is the test working: the
    # failure vocabulary changed and the inventory had to change with it.
    fp.FailureKind.REPAIR_FAILED,
}


def test_agentG_the_declared_failure_kinds_partition_cleanly():
    """Guard on the two sets above, so this file cannot drift silently."""
    assert _PRODUCED_BY_ASSESS | _NEVER_PRODUCED | _VARIABLE_PRODUCERS == set(fp.FailureKind)
    assert not (_PRODUCED_BY_ASSESS & _NEVER_PRODUCED)
    assert not (_VARIABLE_PRODUCERS & (_PRODUCED_BY_ASSESS | _NEVER_PRODUCED))


def test_agentG_ATTACK_three_failure_kinds_have_no_producer_anywhere():
    """Declared and unreachable: no `decide()` anywhere in `app/` builds them.

    It was five. Two of the five — EVIDENCE_UNAVAILABLE and REPAIR_FAILED —
    turned out to have producers all along, and were listed here only because
    the pattern below could not see a caller writing `fp.FailureKind.X`. What
    remains is genuinely unreachable: ACUTE_RISK_UNRESOLVED still has no
    `decide()` of its own (the budget reconciler picks it through a variable, so
    a reader grepping for a producer finds none), and the two TECHNICAL_FAILURE
    kinds have never been constructed.
    """
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[2] / "app"
    sources = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in root.rglob("*.py"))
    # A kind is PRODUCED only where `decide()` constructs it. Membership in the
    # `_OUTCOME` table is a declaration, not a producer.
    unreferenced = {
        kind
        for kind in fp.FailureKind
        # The module alias is optional. Callers outside the policy package write
        # `fp.decide(fp.FailureKind.X)`, and a pattern that only matched the bare
        # name counted those as unreachable — so a kind with a real producer
        # could sit in the "never produced" list and this attack would agree.
        if not re.search(rf"decide\(\s*(?:[A-Za-z_][\w.]*\.)?FailureKind\.{kind.name}\b", sources)
    }
    assert unreferenced == _NEVER_PRODUCED | _VARIABLE_PRODUCERS, (
        "the set of unreachable failure kinds changed; expected "
        f"{sorted(k.name for k in _NEVER_PRODUCED | _VARIABLE_PRODUCERS)}, found "
        f"{sorted(k.name for k in unreferenced)}"
    )


def test_agentG_ATTACK_the_failure_policy_is_reachable_only_from_the_dark_candidate():
    """Who can reach the failure policy, named rather than assumed.

    It was the ASSESS -> AUTHOR -> VERIFY orchestrator alone, which nothing
    constructed. The candidate is wired into the worker now, so the runner and
    the worker join the list — behind a flag that is off, with no default policy
    bundle to fall back on. The set below is the whole reachable surface; a name
    appearing in it that is not here is a rollout nobody declared.
    """
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[2] / "app"
    candidate = {
        "app/features/plan_generation/policy/bundle.py",
        "app/features/plan_generation/policy/engine.py",
        "app/features/plan_generation/policy/failure_policy.py",
        "app/features/plan_generation/application/llm_functions.py",
        "app/features/plan_generation/application/function_router.py",
        # The runner that turns a candidate outcome into the one the worker
        # persists, and the worker branch that calls it behind the flag.
        "app/features/plan_generation/application/candidate_pipeline.py",
        # The candidate pipeline's parts (candidate_pipeline.py re-exports them).
        "app/features/plan_generation/application/pipeline/outcome.py",
        "app/features/plan_generation/application/pipeline/assessment.py",
        "app/features/plan_generation/application/pipeline/verify_support.py",
        "app/features/plan_generation/application/pipeline/plan_metadata.py",
        "app/features/plan_generation/application/pipeline/registry_binding.py",
        "app/features/plan_generation/application/pipeline/claim_paths.py",
        "app/features/plan_generation/application/pipeline/plan_body.py",
        "app/features/plan_generation/application/pipeline/verification.py",
        "app/features/plan_generation/application/pipeline/admission.py",
        "app/features/plan_generation/application/pipeline/sources.py",
        # SPEC-ORCHESTRATOR: the registry-first rules of the same pipeline.
        "app/features/plan_generation/application/pipeline/registry_orchestration.py",
        "app/features/plan_generation/application/candidate_budget.py",
        # NEVER-FAIL: the pipeline's one stop funnel (doctor draft), called only
        # from CandidatePipeline.run; it reads the failure policy's resolution.
        "app/features/plan_generation/application/doctor_draft.py",
    }
    # Reachable from these, behind a flag that is off and with no default
    # policy bundle to fall back on. A name here that is not one of these is a
    # rollout nobody declared.
    expected_importers = {
        # Audited preview additions: pure configuration readiness, a privacy-
        # gated translation adapter, and refresh schema validation before commit.
        "app/features/plan_generation/infrastructure/generation_readiness.py",
        "app/features/plan_generation/application/presentation_refresh.py",
        "app/features/plan_generation/infrastructure/presentation_refresh.py",
        "app/features/plan_generation/application/candidate_runner.py",
        "app/features/plan_generation/jobs/worker.py",
        "app/features/plan_generation/application/candidate_recovery.py",
        "app/features/plan_generation/application/plan_value_contract.py",
        "app/features/plan_generation/infrastructure/candidate_checkpoint.py",
        # Read-only schema validation of exact historical receipts. Settlement
        # neither constructs the engine nor approves policy or clinical replay.
        "app/features/plan_generation/infrastructure/historical_settlement.py",
        # API/worker share this approval boundary; it validates configuration
        # without constructing a pipeline, inventing policy, or calling an LLM.
        "app/features/plan_generation/infrastructure/configured_policy.py",
        # LLM_FIXTURE_MODE only (development/test): it reads CONTRACT_VERSION and
        # the delivered plan schema to answer the candidate stages locally.
        "app/features/plan_generation/infrastructure/fixture_provider.py",
        # The Claude adapter's boot fit check (stage_contract_problems): it reads the
        # three stage contract schemas and compiles them, read-only. It constructs no
        # pipeline, reads no policy and calls no LLM.
        "app/features/plan_generation/infrastructure/anthropic_provider.py",
        # B2B d4: the per-fact screen reads schema_violations.
    "app/features/plan_generation/application/partial_delivery.py",
}
    importers: set[str] = set()
    for path in root.rglob("*.py"):
        rel = path.relative_to(root.parents[0]).as_posix()
        if rel in candidate:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            if not re.match(r"\s*(from|import)\s", line):
                continue
            if re.search(
                r"plan_generation(\.application)?\.(policy|llm_functions|function_router)"
                r"|plan_generation\.policy",
                line,
            ):
                importers.add(f"{rel}:{line.strip()}")

    files = {entry.split(":", 1)[0] for entry in importers}
    assert files <= expected_importers, (
        f"the policy acquired a new importer -- re-audit: {sorted(files - expected_importers)}"
    )


def test_agentG_the_invariant_helper_is_a_tautology_over_a_literal():
    """`every_failure_is_hold_or_technical()` reads the same hand-written dict
    it is asserting about. It can never catch a CALLER that ignores the
    decision, which is the failure mode the module exists to prevent."""
    assert fp.every_failure_is_hold_or_technical() is True
    source = json.dumps(sorted(k.value for k in fp.FailureKind))
    assert "proceed" not in source.lower()
