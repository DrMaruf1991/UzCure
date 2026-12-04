"""A valid plan can never be refused by its own spend caps: the three-call budget.

Every paid call reserves its worst case (output ceiling at the Fast price,
input counted from the request) before it is sent, and the job's reservations
plus spent usage must stay within PLAN_GENERATION_MAX_COST_USD (wire_spend_budget;
token caps apply only when an operator sets them). Preview 2026-10-07: the
retired presentation stage reserved nine translations at the wire cap
(9 x $0.67 > $5) and refused valid plans.

Under the three-call contract (owner, 2026-10-09) the presentation cost moved
into AUTHOR (it writes every text in four languages, so its ceiling is raised to
the 65,536-token bound, candidate_pipeline._author) and VERIFY (one equivalence
judgement per text and language); a doctor's edit adds one translation and one
check (presentation_propagation), charged to the same job. This sizes those
reservations with the production code and the measured clinical worst case.

REAL DEFECT, reported (one parametrized case fails): AUTHOR's four-language
reservation is 128,000 output tokens (65,536 visible x 2, bounded by the model's
128,000; openai_provider.py: output_budget for candidate stages). Authoring keeps
Fast (service_tier_policy: author is not adaptive). On gpt-5.6-sol - the frontier
route a complex case takes when OPENAI_REHAB_AUTHOR_MODEL is unset (its default
"") - that is 128,000 x $40/M = $5.12 of output alone, above the $5 cap: every
such AUTHOR call is refused GENERATION_SPEND_CAP_REACHED before it is sent.
Staging and preview pin gpt-6-sol today (read 2026-10-09), where it fits.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.application.candidate_budget import CaseSignal, budget_for
from app.features.plan_generation.application.context_estimator import count_tokens, limits_for
from app.features.plan_generation.infrastructure import openai_provider as op
from app.features.plan_generation.infrastructure import wire_spend_budget as wsb
from tests.unit.refresh_double import RefreshDouble, refresh

CAP_USD = float(wsb.DEFAULT_MAX_COST_USD)

# Measured on preview 2026-10-07, the heaviest job recorded (ec3f7c23), every
# clinical call of the job summed: $1.329, 38,251 output and 145,005 input tokens.
# Used here as the clinical spend already made and, conservatively, as one call's input.
CLINICAL_WORST_USD = 1.329
CLINICAL_WORST_INPUT = 145_005
# The largest completed English authoring output measured (staging 2026-09-29,
# gpt-5.6-sol, reasoning included; candidate_budget.reasoning_share_for).
AUTHOR_ENGLISH_WORST_OUTPUT = 19_979
# The largest authored source measured on preview (2026-10-07).
LARGEST_MEASURED_SOURCE_CHARS = 22_600
# Tokens per English token, the largest measured on the registry's 2,409
# four-language instructions (ru 2.77, uz 3.64, uz-cyrl 3.83).
MEASURED_WORST_EXPANSION = {"ru": 2.77, "uz": 3.64, "uz-cyrl": 3.83}

SENTENCE = ("Stand with your feet hip-width apart, hold the back of a sturdy chair, and slowly "
            "rise onto your toes; lower your heels over three seconds and stop if pain exceeds 4/10. ")
WORST_SIGNAL = CaseSignal(case_words=5000, medication_count=30, comorbidity_count=20, contraindication_count=20,
                          contradiction_count=10, missing_required_count=10, unresolved_acute_count=5, claim_count=400)


def _reserved_output(model: str, visible: int) -> int:
    """The output a candidate-stage request reserves at the wire (openai_provider)."""
    return min(max(visible, op._MIN_RESPONSES_OUTPUT_TOKENS) * 2, limits_for(model).max_output)


def _fast_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    return float(op._estimate_cost(model, input_tokens, output_tokens, 0, service_tier="fast"))


_AUTHOR_VISIBLE: list[int] = []


def _author_visible() -> int:
    """The visible ceiling the pipeline gives a four-language AUTHOR request,
    read from a bench run of the production pipeline."""
    if _AUTHOR_VISIBLE:
        return _AUTHOR_VISIBLE[0]
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
    from tests.bench.schema_double import SchemaDrivenProvider

    sent = []

    class Provider(SchemaDrivenProvider):
        async def call_with_tool(self, req):
            sent.append(req)
            return await super().call_with_tool(req)

    async def no_sleep(_):
        pass

    pipe = CandidatePipeline(llm=CandidateRecoveryProvider(Provider(hooks=candidate_hooks.HOOKS), sleep=no_sleep),
                             evidence_retriever=BenchEvidence(), exercise_repo=BenchExerciseRepo(),
                             policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench")
    asyncio.run(pipe.run(case_text="Adult after knee surgery. Walking with a frame and clinically stable.",
                         target_language="ru", source_ids=["case_history"],
                         presentation_contract_version=p.MASTER_CONTRACT))
    author = next(r for r in sent if r.generation_stage == "author_grounded_rehabilitation_plan")
    _AUTHOR_VISIBLE.append(author.max_output_tokens)
    return author.max_output_tokens


def _assess_reservation_usd() -> float:
    model = op._ROUTING_MODELS[budget_for("assess_patient_context", WORST_SIGNAL, language="uz-cyrl").routing_tier]
    visible = max(budget_for("assess_patient_context", WORST_SIGNAL, language=lang).max_output_tokens
                  for lang in ("en", "ru", "uz", "uz-cyrl"))
    return _fast_usd(model, CLINICAL_WORST_INPUT, _reserved_output(model, visible))


@pytest.mark.parametrize("author_model", [
    "gpt-6-sol",      # OPENAI_REHAB_AUTHOR_MODEL as staging and preview pin it (2026-10-09)
    "gpt-5.6-terra",  # unpinned, the balanced route
])
def test_the_four_language_author_call_fits_the_plan_cap(author_model):
    visible = _author_visible()
    output = _reserved_output(author_model, visible)
    usd = _assess_reservation_usd() + _fast_usd(author_model, CLINICAL_WORST_INPUT, output)
    assert usd <= CAP_USD, (f"{author_model}: assess + author reserve ${usd:.2f} > ${CAP_USD} "
                            f"(author output {output} tokens from visible {visible})")


def _maximal_master():
    plan = {"reassessment": []}
    while sum(len(t) for t in plan["reassessment"]) + len(SENTENCE) * 3 <= p.MAX_SOURCE_CHARS:
        plan["reassessment"].append(f"{len(plan['reassessment'])} " + SENTENCE * 3)
    return p.make_master(plan)


def test_the_largest_admissible_refresh_fits_the_cap_after_the_measured_clinical_spend():
    double = RefreshDouble()
    refresh(_maximal_master(), double)
    assert [r.tool_name for r in double.requests] == [p.TRANSLATE_STAGE, p.VERIFY_STAGE]
    usd = CLINICAL_WORST_USD
    for request in double.requests:
        model = op._ROUTING_MODELS[request.routing_tier]
        sent = (count_tokens(request.system[0]["text"]) + count_tokens(request.user_message)
                + count_tokens(json.dumps(request.tool_schema, sort_keys=True, ensure_ascii=False)))
        usd += _fast_usd(model, op.reserved_input_tokens(sent), _reserved_output(model, request.max_output_tokens))
    assert usd <= CAP_USD, usd


def test_no_fixed_token_cap_refuses_a_plan_unless_an_operator_sets_one(monkeypatch):
    """Dollars bind every plan; each call reserves its own size, so no job-wide
    token number decides how large a case may be."""
    monkeypatch.delenv("PLAN_GENERATION_MAX_INPUT_TOKENS", raising=False)
    monkeypatch.delenv("PLAN_GENERATION_MAX_OUTPUT_TOKENS", raising=False)
    assert not hasattr(wsb, "DEFAULT_MAX_INPUT_TOKENS") and not hasattr(wsb, "DEFAULT_MAX_OUTPUT_TOKENS")


def test_a_refresh_translation_ceiling_covers_the_measured_worst_expansion():
    """Every sentence at its language's measured worst ratio, plus the answer's JSON."""
    master = _maximal_master()
    double = RefreshDouble()
    refresh(master, double)
    translation = double.requests[0]
    source = json.loads(translation.user_message)["source"]["entries"]
    text = sum(count_tokens(row["text"]) for row in source.values())
    answer = count_tokens(json.dumps({"translations": {key: {"ru": "", "uz": "", "uz_cyrl": ""} for key in source}}))
    assert translation.max_output_tokens >= text * sum(MEASURED_WORST_EXPANSION.values()) + answer


def test_the_author_ceiling_holds_four_languages_of_the_largest_measured_plan():
    """The largest measured English authoring output, plus every text of the
    largest measured source again in English and in three languages at the
    measured worst ratios, fits the AUTHOR's reasoning-inclusive reservation."""
    english = count_tokens(SENTENCE * (LARGEST_MEASURED_SOURCE_CHARS // len(SENTENCE) + 1))
    entries = english * (1 + sum(MEASURED_WORST_EXPANSION.values()))
    for model in ("gpt-6-sol", "gpt-5.6-terra", "gpt-5.6-sol"):
        assert AUTHOR_ENGLISH_WORST_OUTPUT + entries <= _reserved_output(model, _author_visible()), model


def test_the_frontier_author_that_cannot_fit_steps_down_to_a_route_that_does():
    """D1, the defect this file pinned: the unpinned frontier route's worst-case
    four-language author reservation exceeds the cap, so the adapter routes the
    balanced tier instead, before any request (cost-aware hybrid routing,
    test_a_frontier_route_that_cannot_fit_the_cap_steps_down). This states the
    measured numbers that make the step-down necessary and sufficient."""
    visible = _author_visible()
    frontier, balanced = op._ROUTING_MODELS["frontier"], op._ROUTING_MODELS["balanced"]
    assess = _assess_reservation_usd()
    over = assess + _fast_usd(frontier, CLINICAL_WORST_INPUT, _reserved_output(frontier, visible))
    fits = assess + _fast_usd(balanced, CLINICAL_WORST_INPUT, _reserved_output(balanced, visible))
    assert over > CAP_USD, "the frontier route fits now: the step-down is no longer needed"
    assert fits <= CAP_USD, f"no route fits the cap: balanced reserves ${fits:.2f}"
