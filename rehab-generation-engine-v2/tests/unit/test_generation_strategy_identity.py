"""OWNER EXPERIMENT (2026-10-16): the generation strategy is identity, not a flag.

`three_stage` stays the default everywhere. `single_llm` is admitted only on a
staging deployment for an allow-listed synthetic patient, decided server-side;
anything else is refused with a typed reason before anything is recorded or
dispatched. Each strategy names the stages a job may dispatch, each once.
"""

import pytest

from app.features.plan_generation.application import generation_strategy as gs
from app.features.plan_generation.application.dispatch_budget import GENERATION_STAGES


def test_no_strategy_is_the_production_contract_everywhere():
    for deployment in (None, "local", "test", "staging", "production"):
        assert gs.resolve_strategy(None, patient_id=1, deployment=deployment, allowed_patients=()) == "three_stage"
        assert gs.resolve_strategy("three_stage", patient_id=None, deployment=deployment, allowed_patients=()) == "three_stage"


def test_an_unknown_strategy_is_refused_by_name():
    with pytest.raises(gs.StrategyNotAuthorized) as refused:
        gs.resolve_strategy("two_stage", patient_id=1, deployment="staging", allowed_patients={1})
    assert refused.value.code == "GENERATION_STRATEGY_UNKNOWN"


@pytest.mark.parametrize("deployment", [None, "local", "test", "production"])
def test_single_llm_is_refused_off_staging_even_for_an_allow_listed_patient(deployment):
    with pytest.raises(gs.StrategyNotAuthorized) as refused:
        gs.resolve_strategy("single_llm", patient_id=166, deployment=deployment, allowed_patients={166})
    assert refused.value.code == "GENERATION_STRATEGY_NOT_AUTHORIZED"


@pytest.mark.parametrize("patient_id", [167, None, "x"])
def test_single_llm_is_refused_for_a_patient_not_allow_listed(patient_id):
    with pytest.raises(gs.StrategyNotAuthorized) as refused:
        gs.resolve_strategy("single_llm", patient_id=patient_id, deployment="staging", allowed_patients={166})
    assert refused.value.code == "GENERATION_STRATEGY_NOT_AUTHORIZED"


def test_single_llm_is_admitted_on_staging_for_an_allow_listed_patient():
    assert gs.resolve_strategy("single_llm", patient_id="166", deployment="staging",
                               allowed_patients=gs.allowed_experiment_patients("166, 167;x")) == "single_llm"


def test_the_allow_list_is_integers_only_and_never_widened():
    assert gs.allowed_experiment_patients("") == frozenset()
    assert gs.allowed_experiment_patients(" 1,2 , x, -3 ") == frozenset({1, 2})
    assert gs.allowed_experiment_patients([4, "5"]) == frozenset({4, 5})


def test_each_strategy_names_its_stages_once_and_its_generation_requests():
    three = gs.contract_for(None)
    assert three.name == "three_stage" and three.stages == GENERATION_STAGES and three.generation_requests == 2
    one = gs.contract_for("single_llm")
    assert one.stages == ("author_complete_plan_single_request", "verify_complete_artifact")
    assert one.generation_requests == 1 and one.physical_call_cap == 2
    # The experiment's request is its own stage: never ASSESS or AUTHOR in disguise.
    assert not set(one.stages) & set(GENERATION_STAGES[:2])


def test_a_persisted_payload_naming_its_strategy_is_read_by_the_worker_command():
    """routes.enqueue_plan_job writes payload["generation_strategy"]; the worker's
    GeneratePlanCommand forbids extras, so the field must be a field (a job would
    otherwise fail validation at pickup, for every strategy)."""
    from app.features.plan_generation.domain import GeneratePlanCommand

    base = {"doctor_id": 1, "clinic_id": 1, "case_history_text": "x" * 40}
    assert GeneratePlanCommand.model_validate(base).generation_strategy == "three_stage"
    assert GeneratePlanCommand.model_validate({**base, "generation_strategy": "single_llm"}).generation_strategy == "single_llm"
    with pytest.raises(Exception):
        GeneratePlanCommand.model_validate({**base, "generation_strategy": "two_stage"})
