"""Priced real recorder/wire-ledger interleavings, without provider HTTP.

Under the three-call contract (owner, 2026-10-09) the clinical work IS the whole
generation: ASSESS, AUTHOR and one VERIFY, each priced at the wire ledger, and no
presentation request is ever bought by a generation, however much budget is left
(the four presentations come from the three calls; a translation request belongs
only to a doctor's edit). A second verification batch and a repair/recheck no
longer exist to be prioritised.
"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.infrastructure.wire_spend_budget import reserve_wire_budget
from tests.unit.test_the_logical_call_contract_is_a_code_property import A, W, V, R, Q, leaf  # noqa: F401


@pytest.mark.parametrize("clinical_stages", [(V,)], ids=["one_verification"])
@pytest.mark.parametrize("optional_funded", [False, True], ids=["near_cap", "ample_budget"])
@pytest.mark.parametrize("dimension", ["cost_usd", "input_tokens", "output_tokens"])
async def test_all_clinical_work_keeps_priority_at_the_actual_wire_ledger(
    leaf, monkeypatch, clinical_stages, optional_funded, dimension  # noqa: F811
):
    env = {"cost_usd": "PLAN_GENERATION_MAX_COST_USD",
           "input_tokens": "PLAN_GENERATION_MAX_INPUT_TOKENS",
           "output_tokens": "PLAN_GENERATION_MAX_OUTPUT_TOKENS"}
    # Clinical envelopes fit exactly; optional work fits only in the control, which
    # funds one chunk's whole presentation set: a translation and a check per locale.
    count = len(clinical_stages) + (6 if optional_funded else 0)
    monkeypatch.setenv(env[dimension], str(count * (0.04 if dimension == "cost_usd" else 100)))
    sent = []
    amounts = {"cost_usd": "0.04" if dimension == "cost_usd" else "0",
               "input_tokens": 100 if dimension == "input_tokens" else 0,
               "output_tokens": 100 if dimension == "output_tokens" else 0}

    class PricedWire:
        async def call_with_tool(self, req):
            charged = {key: ("0" if key == "cost_usd" else 0) for key in amounts} if req.generation_stage in (A, W) else amounts
            await reserve_wire_budget(**charged, model="priced-offline-fixture")
            sent.append(req.generation_stage)
            answer = {}
            if req.generation_stage in (p.TRANSLATE_STAGE, p.VERIFY_STAGE):
                source = json.loads(req.user_message)["source"]["entries"]
                translating = req.generation_stage == p.TRANSLATE_STAGE
                field = "translations" if translating else "faithful"
                asked = list(req.tool_schema["properties"][field]["properties"])
                answer = {field: {
                    lang: {key: row["text"] if translating else True for key, row in source.items()}
                    for lang in asked}}
            return SimpleNamespace(tool_input=answer, input_tokens=charged["input_tokens"],
                                   output_tokens=charged["output_tokens"],
                                   estimated_cost_usd=float(charged["cost_usd"]))

    provider = RecordingLLMProvider(PricedWire(), record_artifacts=False)
    call_ledger.begin("priority-" + dimension + str(optional_funded) + str(len(clinical_stages)), 1)
    spend_ledger.begin()
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.features.plan_generation.api.review_route_harness import plan

    class PricedClinicalPipeline(CandidatePipeline):
        async def _run(self, outcome, *args, **kwargs):
            # Replace clinical semantics, not scheduling, recorder or budget.
            # The real run() must wait for this entire clinical sequence.
            for stage in (A, W, *clinical_stages):
                await provider.call_with_tool(SimpleNamespace(generation_stage=stage))
                await asyncio.sleep(0)
                assert p.TRANSLATE_STAGE not in sent, "Optional work stole a later clinical reservation"
            body = {key: value for key, value in plan().items() if key != "__meta"}
            body["output_language"] = "en"
            outcome.artifact = {"plan": body}
            return outcome

    pipeline = PricedClinicalPipeline(llm=provider, evidence_retriever=None, exercise_repo=None,
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench")
    result = await pipeline.run(case_text="offline synthetic fixture", target_language="ru",
                                source_ids=[], presentation_contract_version=p.MASTER_CONTRACT)
    views = result.artifact["plan_presentations"]
    # Exactly the three calls, in order, whatever budget remains for anything else.
    assert sent == [A, W, *clinical_stages]
    assert views["presentations"]["en"]["state"] == "READY"
    with leaf.sessions() as db:
        from app.models.plan_generation_call import PlanGenerationCall
        rows = db.query(PlanGenerationCall).all()
        assert [row.stage for row in rows] == [A, W, *clinical_stages]
        assert all(row.outcome == "completed" for row in rows)
