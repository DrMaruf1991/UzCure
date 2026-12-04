"""Reviewed names cannot add an uncited registry identity to Verify's sources."""
from __future__ import annotations

import asyncio
import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.pipeline.registry_binding import bind_media, RegistryTranslationUnavailable
from app.features.plan_generation.application.registry_naming import registry_display_name
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider
from tests.readiness.test_the_registry_names_one_exercise_once import _catalogue_candidates, _identity

IDS = ("DPN_BALANCE_SLS_001", "NEURO_BRAIN_BAL_SINGLE_LEG_001")


def candidates():
    rows = {row.exercise_id: row for row in _catalogue_candidates()}
    assert not set(IDS) & _identity().withheld_ids
    result = [rows[identifier] for identifier in IDS]
    assert [row.safety_level for row in result] == ["low", "high"]
    return result


def plan(identifier, name, field="exercise_id"):
    return {"phases": [{"exercises": [{field: identifier, "name": name}]}]}


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
@pytest.mark.parametrize("selected", IDS)
def test_an_explicit_identity_never_expands_through_its_reviewed_display_name(language, selected):
    rows = candidates()
    selected_row = next(row for row in rows if row.exercise_id == selected)
    body = plan(selected, registry_display_name(selected_row, language))
    kept, omitted = CandidatePipeline.__new__(CandidatePipeline)._verifier_candidates(rows, body, language)
    assert [row["registry_id"] for row in kept] == [selected]
    assert kept[0]["safety_level"] == selected_row.safety_level
    assert omitted == 1


@pytest.mark.parametrize("field", ["exercise_id", "registry_id"])
def test_an_unknown_explicit_id_is_never_rescued_by_a_known_name(field):
    rows = candidates()
    body = plan("NOT_OFFERED_ID", rows[1].canonical_name, field)
    kept, omitted = CandidatePipeline.__new__(CandidatePipeline)._verifier_candidates(rows, body)
    assert kept == [] and omitted == 2
    with pytest.raises(RegistryTranslationUnavailable, match="not an offered registry row"):
        bind_media(body, {row.exercise_id: row for row in rows}, "en", include_media=False)


def test_a_name_without_an_id_does_not_bind_a_registry_source():
    rows = candidates()
    kept, omitted = CandidatePipeline.__new__(CandidatePipeline)._verifier_candidates(
        rows, {"phases": [{"exercises": [{"name": rows[1].canonical_name}]}]})
    assert kept == [] and omitted == 2


def test_legacy_registry_id_and_upstream_reviewed_name_binding_keep_the_exact_identity():
    rows = candidates()
    body = plan(IDS[0], "Authored synonym", "registry_id")
    bound, _, _ = bind_media(body, {row.exercise_id: row for row in rows}, "en", include_media=False)
    exercise = bound["phases"][0]["exercises"][0]
    assert exercise["registry_id"] == IDS[0]
    assert exercise["registry_provenance"]["registry_id"] == IDS[0]
    assert exercise["name"] == registry_display_name(rows[0], "en")
    kept, omitted = CandidatePipeline.__new__(CandidatePipeline)._verifier_candidates(rows, bound)
    assert [row["registry_id"] for row in kept] == [IDS[0]] and omitted == 1


@pytest.mark.parametrize("body", [None, {}, {"phases": []}])
def test_a_source_cited_only_by_a_statement_travels_without_a_prescribed_exercise(body):
    rows = candidates()
    statements = [{"claim_path": "safety_alerts.0", "provenance": {"channel": "REGISTRY", "registry_id": IDS[1]}}]
    kept, omitted = CandidatePipeline.__new__(CandidatePipeline)._verifier_candidates(rows, body, "en", statements)
    assert [row["registry_id"] for row in kept] == [IDS[1]] and omitted == 1


def test_no_plan_and_no_citation_sends_no_registry_source():
    kept, omitted = CandidatePipeline.__new__(CandidatePipeline)._verifier_candidates(candidates(), None)
    assert kept == [] and omitted == 2


@pytest.mark.parametrize("selected", IDS)
def test_actual_three_stage_request_excludes_the_uncited_current_name_collision(monkeypatch, selected):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    rows = candidates()
    selected_row = next(row for row in rows if row.exercise_id == selected)
    seen = []
    def author(request, value):
        value = candidate_hooks.author(request, value)
        value["plan"]["phases"][0]["exercises"][0].update(
            exercise_id=selected, name=registry_display_name(selected_row, "en"))
        other = next(identifier for identifier in IDS if identifier != selected)
        assert other.lower() not in CandidatePipeline._cited_identifiers(value["plan"], value.get("statements") or [])
        return value
    def verify(request, value):
        seen.extend(json.loads(request.user_message)["shared_context"]["registry_candidates"])
        return candidate_hooks.verify(request, value)
    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS,
        "author_grounded_rehabilitation_plan": author, "verify_complete_artifact": verify})
    pipeline = CandidatePipeline(llm=provider, evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=[*rows, *bench_pool(24)]),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench")
    outcome = asyncio.run(pipeline.run(case_text="An adult has a documented rehabilitation need.",
                                     target_language="en", source_ids=["case_history"]))
    assert outcome.failure is None
    assert [call.stage for call in provider.calls] == ["assess_patient_context",
        "author_grounded_rehabilitation_plan", "verify_complete_artifact"]
    variant_rows = [row for row in seen if row["registry_id"] in IDS]
    assert variant_rows and {row["registry_id"] for row in variant_rows} == {selected}
    assert all(row["safety_level"] == selected_row.safety_level for row in variant_rows)
