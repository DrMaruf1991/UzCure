"""Recorded safety follows the exact registry ID into both clinical stages.

The SQL mapping retained SafetyLevel, but its shared model-facing projection
dropped it. Different same-name variants reached Author/Verify without their
recorded moderate/high distinction. These tests preserve source values;
the offline contract double establishes no clinical suitability verdict.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.pipeline.sources import SourcesMixin
from app.features.plan_generation.application.registry_naming import registry_display_name
from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
from app.features.plan_generation.policy.bundle import bundle_from_payload
from app.models.exercise_library import ExerciseLibrary
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider
from tests.readiness.test_the_registry_names_one_exercise_once import (
    LANGUAGES,
    _catalogue_candidates,
    _identity,
)
from tests.unit.test_registry_target_coverage import registry_db as registry_db  # noqa: PLC0414 - pytest fixture re-export

VARIANTS = ("ACL_PERTURBATION_001", "NEURO_BRAIN_BAL_PERTURB_001")


def _variants():
    by_id = {row.exercise_id: row for row in _catalogue_candidates()}
    return [by_id[identifier] for identifier in VARIANTS]


@pytest.mark.parametrize("language", LANGUAGES)
def test_author_and_verifier_contexts_keep_both_same_name_variants(language):
    candidates = _variants()
    assert not set(VARIANTS) & _identity().withheld_ids
    assert [row.safety_level for row in candidates] == ["moderate", "high"]
    needs = [{"need_id": "context-example", "query": "Perturbation training", "origin_ids": [],
              "candidates": [{"exercise_id": row.exercise_id, "rank": rank}
                             for rank, row in enumerate(candidates, 1)]}]
    author = SourcesMixin._author_registry_context(needs, candidates, language)
    assert [row["registry_id"] for row in author["registry_candidates_by_need"][0]["candidates"]] == list(VARIANTS)
    plan = {"phases": [{"exercises": [{"exercise_id": row.exercise_id, "name": row.canonical_name}
                                      for row in candidates]}]}
    verifier, withheld = CandidatePipeline.__new__(CandidatePipeline)._verifier_candidates(candidates, plan, language)
    assert withheld == 0
    for rows in (author["registry_candidates"], verifier):
        by_id = {row["registry_id"]: row for row in rows}
        assert set(by_id) == set(VARIANTS)
        for candidate in candidates:
            assert by_id[candidate.exercise_id]["specialty"] == candidate.specialty
            assert by_id[candidate.exercise_id]["safety_level"] == candidate.safety_level


@pytest.mark.parametrize("unrecorded", [None, ""])
def test_an_unrecorded_level_never_acquires_a_default_or_the_other_variants_level(unrecorded):
    known, other = _variants()
    unknown = replace(other, safety_level=unrecorded)
    rows = [SourcesMixin._candidate_row(row) for row in (known, unknown)]
    assert rows[0]["safety_level"] == known.safety_level
    assert "safety_level" not in rows[1]
    assert unknown.safety_level == unrecorded, "projection must not modify the source"


def test_sql_reads_preserve_variants_and_keep_conflicted_or_unapproved_ids_out(registry_db, monkeypatch):
    """Real repository eligibility precedes both model projections.

    The disposable SQLite table holds two actual contextual variants, the
    existing pinned Dead Bug conflict, and inactive/unapproved controls.
    No provider or live database participates.
    """
    source = {row.exercise_id: row for row in _catalogue_candidates()}
    conflicted = {"SPINE_DEAD_BUG_001", "SPINE_LBP_DEAD_BUG_001"}
    blocked = {"ACL_BALANCE_SINGLE_001": (False, "approved"),
               "ANKLE_BALANCE_SINGLE_001": (True, "pending_review")}
    for identifier in [*VARIANTS, *sorted(conflicted), *blocked]:
        candidate = source[identifier]
        active, approval = blocked.get(identifier, (True, "approved"))
        registry_db.add(ExerciseLibrary(
            exercise_id=identifier, canonical_name=candidate.canonical_name,
            specialty=candidate.specialty, safety_level=candidate.safety_level,
            display_name={"en": candidate.display_name_en, "ru": candidate.display_name_ru,
                          "uz-Latn": candidate.display_name_uz_latn, "uz-Cyrl": candidate.display_name_uz_cyrl},
            instructions=candidate.instructions, applicable_conditions=candidate.applicable_conditions,
            is_active=active, approval_status=approval, video_status="unavailable",
        ))
    registry_db.commit()
    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.embedding_provider.build_embedding_provider",
        lambda: (_ for _ in ()).throw(RuntimeError("offline registry regression")),
    )
    repo = SqlExerciseRepo(registry_db)

    async def read():
        rows = await repo.rows_for([*VARIANTS, *conflicted, *blocked, "UNKNOWN_ID"])
        for identifier in [*conflicted, *blocked, "UNKNOWN_ID"]:
            assert await repo.get(exercise_id=identifier) is None
        pool = await repo.pool_for(specialties=[], condition_keywords=[], limit=40,
                                   functional_targets=["Dead Bug Exercise"])
        found = await repo.registry_by_need(
            needs=[{"need_id": "variants", "query": "Perturbation training"},
                   {"need_id": "withheld", "query": "Dead Bug Exercise"}],
            plan_language="en", top_k=5)
        return rows, pool, found

    rows, pool, found = asyncio.run(read())
    assert set(rows) == set(VARIANTS)
    assert not {row.exercise_id for row in pool} & (conflicted | set(blocked))
    offered = {row.exercise_id: row for row in found["exercises"]}
    assert set(offered) == set(VARIANTS)
    assert {row["exercise_id"] for row in found["needs"][0]["candidates"]} == set(VARIANTS)
    assert not {row["exercise_id"] for need in found["needs"] for row in need["candidates"]} & (conflicted | set(blocked))
    for identifier in VARIANTS:
        assert rows[identifier].safety_level == source[identifier].safety_level
        assert offered[identifier].safety_level == source[identifier].safety_level
    author = SourcesMixin._author_registry_context(found["needs"], list(offered.values()))
    assert {row["registry_id"]: row["safety_level"] for row in author["registry_candidates"]} == {
        identifier: source[identifier].safety_level for identifier in VARIANTS}


@pytest.mark.parametrize("selected", VARIANTS)
def test_actual_author_and_verifier_requests_receive_the_selected_source_level(monkeypatch, selected):
    """Actual pipeline request JSON carries the source value in three stages.

    The authored prescription is synthetic; both registry identities and
    their safety values come unchanged from the current pinned source.
    """
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    candidates = _variants()
    seen = {"author": [], "verifier": []}

    def author(request, value):
        seen["author"] = json.loads(request.user_message)["registry_candidates"]
        value = candidate_hooks.author(request, value)
        exercise = value["plan"]["phases"][0]["exercises"][0]
        reviewed_name = registry_display_name(next(row for row in candidates if row.exercise_id == selected), "en")
        assert reviewed_name, "This regression must use the source's actual reviewed name"
        exercise.update(exercise_id=selected, name=reviewed_name)
        other = set(VARIANTS) - {selected}
        cited = CandidatePipeline._cited_identifiers(value["plan"], value.get("statements") or [])
        assert not {identifier.lower() for identifier in other} & cited, "The control must not explicitly cite the other variant"
        return value

    def verify(request, value):
        seen["verifier"].extend(json.loads(request.user_message)["shared_context"]["registry_candidates"])
        return candidate_hooks.verify(request, value)

    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS,
        "author_grounded_rehabilitation_plan": author, "verify_complete_artifact": verify})
    pipeline = CandidatePipeline(llm=provider, evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=[*candidates, *bench_pool(24)]),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench")
    outcome = asyncio.run(pipeline.run(case_text="An adult has a documented rehabilitation need.",
                                      target_language="en", source_ids=["case_history"]))
    assert outcome.failure is None, (outcome.failure, outcome.findings)
    assert [call.stage for call in provider.calls] == ["assess_patient_context",
        "author_grounded_rehabilitation_plan", "verify_complete_artifact"]
    expected = {row.exercise_id: row for row in candidates}
    author_rows = {row["registry_id"]: row for row in seen["author"] if row["registry_id"] in expected}
    assert set(author_rows) == set(VARIANTS)
    for identifier, row in author_rows.items():
        assert row["safety_level"] == expected[identifier].safety_level
        assert row["specialty"] == expected[identifier].specialty
    judged = [row for row in seen["verifier"] if row["registry_id"] == selected]
    assert judged
    assert all(row["safety_level"] == expected[selected].safety_level for row in judged)
    assert {row["registry_id"] for row in seen["verifier"] if row["registry_id"] in VARIANTS} == {selected}
    assert outcome.artifact["plan"]["phases"][0]["exercises"][0]["exercise_id"] == selected
