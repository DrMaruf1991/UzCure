from dataclasses import replace
import pytest
from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider, _estimate_cost
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import _Client, _request, _response

@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["en","ru","uz","uz-cyrl"])
@pytest.mark.parametrize("route", ["balanced","frontier"])
async def test_author_trial_changes_only_model_and_keeps_one_dispatch(language,route):
    request=replace(_request(),generation_stage="author_grounded_rehabilitation_plan",routing_tier=route,user_message=language)
    wires=[]
    for model in ("","gpt-6-sol"):
        client=_Client(_response({"required_value":"ok"}))
        await OpenAILLMProvider(client=client,api_key="test",rehab_author_model=model,rehab_fast_enabled=True).call_with_tool(request)
        assert len(client.responses.calls)==1
        wires.append(dict(client.responses.kwargs))
    assert wires[1].pop("model")=="gpt-6-sol"
    base_model=wires[0].pop("model")
    assert base_model in {"gpt-5.6-sol","gpt-5.6-terra"}
    # The ONE other difference allowed: each model's reasoning-inclusive output
    # ceiling follows its own measured reasoning reserve (context_estimator:
    # Sol authoring 40%, Terra authoring the 65% profile - Terra measured up to
    # 62.9%, so one shared reserve would truncate Terra or give Sol room to run
    # away, as job 40bb1b8b did at 62,726 tokens).
    from app.features.plan_generation.application.context_estimator import limits_for, output_ceiling_for
    for wire,model in ((wires[0],base_model),(wires[1],"gpt-6-sol")):
        assert wire.pop("max_output_tokens")==output_ceiling_for(request.max_output_tokens,request.generation_stage,model,wire_cap=limits_for(model).max_output,reasoning_effort=request.thinking_effort or "medium")
    assert wires[1]==wires[0]

@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["assess_patient_context","verify_complete_artifact","repair_rejected_artifact_paths","recheck_repaired_artifact_paths","legacy_generation"])
async def test_other_stages_keep_existing_models(stage):
    wires=[]
    for override in ("","gpt-6-sol"):
        client=_Client(_response({"required_value":"ok"}))
        await OpenAILLMProvider(client=client,api_key="test",rehab_author_model=override).call_with_tool(replace(_request(),generation_stage=stage))
        wires.append(client.responses.kwargs)
    assert wires[0]==wires[1]


def test_unmeasured_model_is_not_silently_admitted():
    with pytest.raises(ValueError):
        OpenAILLMProvider(api_key="test",rehab_author_model="unmeasured-model")


def test_sol_pricing_accounts_for_returned_fast_tier():
    standard=_estimate_cost("gpt-6-sol",1_000_000,1_000_000,0,service_tier="default")
    fast=_estimate_cost("gpt-6-sol",1_000_000,1_000_000,0,service_tier="fast")
    assert standard==19.0
    assert fast==38.0
