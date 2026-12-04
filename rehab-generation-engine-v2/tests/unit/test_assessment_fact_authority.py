"""Quote membership cannot promote model interpretation to source authority."""
import asyncio
import json
from copy import deepcopy

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_runner import to_generation_outcome
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_october_policy_execution import POLICY


def execute(monkeypatch, *, source, value, language="en", structured=None):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    seen = {}

    def assess(req, answer):
        answer = candidate_hooks.assess(req, answer)
        answer["facts"][0].update(
            source_quote=source, value=value, category="medication",
            temporality="current", presence="present", certainty="confirmed",
        )
        return answer

    def author(req, answer):
        seen["author"] = json.loads(req.user_message)
        return candidate_hooks.author(req, answer)

    def verify(req, answer):
        seen["verify"] = json.loads(req.user_message)["shared_context"]
        return candidate_hooks.verify(req, answer)

    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS,
        "assess_patient_context": assess,
        "author_grounded_rehabilitation_plan": author,
        "verify_complete_artifact": verify})
    pipeline = CandidatePipeline(llm=provider, evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(), policy=bundle_from_payload(POLICY), provider_name="openai")
    outcome = asyncio.run(pipeline.run(case_text=source, target_language=language,
        source_ids=["case_history"], structured=structured))
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings)
    assert outcome.physical_calls == 3
    return outcome, seen


@pytest.mark.parametrize("source,value", [
    ("At home he took aspirin 100 mg once daily", "Aspirin 100 mg orally once daily"),
    ("During admission walking took 29 seconds; at discharge it took 21 seconds.", "Current walking takes 29 seconds."),
    ("В стационаре получал парацетамол; при выписке не назначен.", "Парацетамол принимается сейчас."),
    ("Qabulda yordam kerak edi; chiqishda mustaqil yurdi.", "Hozir yurish uchun yordam kerak."),
    ("Қабулда ёрдам керак эди; чиқишда мустақил юрди.", "Ҳозир юриш учун ёрдам керак."),
])
def test_model_paraphrase_is_never_accepted_source_authority(monkeypatch, source, value):
    _, seen = execute(monkeypatch, source=source, value=value)
    for stage in ("author", "verify"):
        fact = seen[stage]["accepted_facts"][0]
        # The paraphrase never travels; the quote travels once (no `value` copy of it).
        assert value not in json.dumps(fact, ensure_ascii=False)
        assert "value" not in fact
        assert fact["source_quote"] == source
        assert fact["authority"] == "source_quote_only"
        assert not ({"category", "presence", "temporality", "certainty", "laterality", "reporter"} & fact.keys())
        assert seen[stage]["original_sources"]["case_history"] == source


def test_wrong_model_labels_are_not_presented_as_verified_doctor_facts(monkeypatch):
    source = "During admission walking took 29 seconds; at discharge it took 21 seconds."
    outcome, _ = execute(monkeypatch, source=source, value="Current walking takes 29 seconds.")
    result = to_generation_outcome(outcome, "en").plan.model_dump()
    fact = result["case_facts"][0]
    assert fact["source_quote"] == source
    assert fact["annotation_authority"] == "unverified"
    assert fact["category"] == "source_excerpt"
    assert fact["temporality"] == fact["presence"] == fact["certainty"] == ""
    assert fact["assessment_annotations"]["temporality"] == "current"
    assert fact["assessment_annotations"]["category"] == "medication"


def test_previously_accepted_structured_record_retains_its_authority(monkeypatch):
    fact = {"category": "functional_status", "field": "diagnosis", "value": "Recorded clinician observation",
            "source_quote": "Recorded clinician observation", "source_id": "case_history",
            "presence": "present", "temporality": "current", "certainty": "confirmed"}
    original = deepcopy(fact)
    outcome, seen = execute(monkeypatch, source="A stable follow-up observation.",
        value="A different model interpretation.", structured={"accepted_facts": [fact]})
    assert fact == original
    for stage in ("author", "verify"):
        accepted = seen[stage]["accepted_facts"][0]
        assert accepted["value"] == original["value"]
        assert accepted["temporality"] == "current"
        assert "_source_membership_only" not in accepted
    doctor = to_generation_outcome(outcome, "en").plan.model_dump()["case_facts"][0]
    assert doctor["annotation_authority"] == "accepted_record"
    assert doctor["temporality"] == "current"


@pytest.mark.parametrize("change", ["promote", "omit", "delete", "quote"])
def test_client_edit_cannot_promote_an_extracted_fact_to_accepted_record(change):
    from tests.unit.test_doctor_review_survives_public_projection import _stored_public_plan
    from tests.unit.test_a_refused_registry_exercise_is_a_doctor_draft_not_a_lost_plan import _EditRepo, _edit
    from app.features.plan_generation.application.approval_use_case import EditPlanUseCase
    stored = _stored_public_plan()
    source_fact = {"category": "source_excerpt", "source_quote": "A past observation.",
                   "annotation_authority": "unverified", "temporality": "",
                   "assessment_annotations": {"temporality": "current"}}
    stored["case_facts"] = [deepcopy(source_fact)]
    repo = _EditRepo(stored)
    forged = deepcopy(stored)
    if change == "promote":
        forged["case_facts"][0].update(annotation_authority="accepted_record", temporality="current")
    elif change == "omit":
        forged.pop("case_facts")
    elif change == "delete":
        forged["case_facts"] = []
    else:
        forged["case_facts"][0]["source_quote"] = "A fabricated current observation."
    forged["phases"][0]["exercises"][0]["instructions"] = "Updated instruction in authorized Doctor edit."
    asyncio.run(EditPlanUseCase(repo).execute(_edit(forged, repo)))
    assert repo.updated["case_facts"][0] == source_fact
    assert repo.updated["phases"][0]["exercises"][0]["instructions"] == forged["phases"][0]["exercises"][0]["instructions"]


def test_client_cannot_create_source_facts_when_server_has_none():
    from tests.unit.test_doctor_review_survives_public_projection import _stored_public_plan
    from tests.unit.test_a_refused_registry_exercise_is_a_doctor_draft_not_a_lost_plan import _EditRepo, _edit
    from app.features.plan_generation.application.approval_use_case import EditPlanUseCase
    stored = _stored_public_plan()
    stored.pop("case_facts", None)
    repo = _EditRepo(stored)
    forged = deepcopy(stored)
    forged["case_facts"] = [{"category": "index_condition", "source_quote": "Invented",
                             "annotation_authority": "accepted_record"}]
    asyncio.run(EditPlanUseCase(repo).execute(_edit(forged, repo)))
    assert not repo.updated.get("case_facts")
