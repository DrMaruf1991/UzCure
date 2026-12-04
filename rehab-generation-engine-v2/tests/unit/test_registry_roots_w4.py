# ruff: noqa: F811
"""W4 registry roots (RG-1, RG-2, RG-3, RG-4, RG-7, DB-6), each reproduced first.

Live evidence (staging, 2026-10-04, jobs cb795dc4 en / 84b2265e ru / 121cdb3c uz
/ 8920ff70 uz-Cyrl; offline replay of their recorded Call 1 outputs and pools):

* RG-4: Call 1 received all 2,424 canonical exercise names (85.6 KB).
* RG-1: Call 1 copied bare names with no population: 1/11, 7/14, 6/14 offered
  functional rows came from other populations (TKA, cardiac, RA, CP variants).
* RG-2: every row has quality_score 100 and no difficulty_rank, so a large
  condition bucket was ordered by exercise_id (NEURO_OVERGROUND_GAIT_001 at
  185 of 327 for a stroke case).
* RG-3: 8 of 20 delivered exercises were AI-authored with no stated gap; the ru
  plan recreated a stair task its pool held (GER_FALL_STAIR_TRAIN_001).
* RG-7: with 0 registry rows used, the whole 40-row pool went to Call 3.
* DB-6: the active catalogue was read two to three times per job.

These fixtures establish availability, ranking and review behaviour, never
clinical fit.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest
import sqlalchemy as sa

from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
from tests.unit.test_registry_target_coverage import ids, registry_db, row  # noqa: F401


def select(db, *, conditions=(), targets=(), specialties=(), regions=(), limit=40):
    return asyncio.run(SqlExerciseRepo(db).pool_for(
        specialties=list(specialties), condition_keywords=list(conditions),
        body_regions=list(regions), functional_targets=list(targets), limit=limit))


# ── RG-1: a task phrase resolves to this patient's population first ──────────

def test_a_task_phrase_resolves_to_the_variant_listed_for_the_patients_condition(registry_db):
    registry_db.add_all([
        row("A_TKA_GAIT", ["total_knee_arthroplasty"], name="Gait Training (TKA)", specialty="msk"),
        row("Z_NEURO_GAIT", ["stroke_ischemic"], name="Gait Training (Neuro)", specialty="neuro"),
        row("M_STROKE_OTHER", ["stroke_ischemic"], name="Mirror Therapy", specialty="neuro"),
    ])
    registry_db.commit()
    found = select(registry_db, conditions=["stroke_ischemic"], targets=["gait training"],
                   specialties=["neuro"], limit=1)
    assert ids(found) == ["Z_NEURO_GAIT"]
    assert found.functional_targeting["targets"][0]["status"] == "offered"


def test_a_task_phrase_never_offers_a_row_that_fits_neither_condition_nor_specialty(registry_db):
    registry_db.add(row("A_TKA_GAIT", ["total_knee_arthroplasty"], name="Gait Training (TKA)", specialty="msk"))
    registry_db.commit()
    assert select(registry_db, conditions=["stroke_ischemic"], targets=["gait training"],
                  specialties=["neuro"]) == []


def test_an_exact_maintained_name_keeps_its_slot_and_the_population_variant_follows(registry_db):
    registry_db.add_all([
        row("A_TKA_GAIT", ["total_knee_arthroplasty"], name="Gait Training", specialty="msk"),
        row("Z_NEURO_GAIT", ["stroke_ischemic"], name="Gait Training (Neuro)", specialty="neuro"),
    ])
    registry_db.commit()
    assert ids(select(registry_db, conditions=[], targets=["Gait Training"],
                      specialties=["neuro"], limit=2)) == ["A_TKA_GAIT", "Z_NEURO_GAIT"]


# ── RG-2: a large equal-quality bucket is ranked for the case, not by id ─────

def test_the_first_slot_of_a_large_bucket_goes_to_the_row_the_case_points_at(registry_db):
    registry_db.add_all(
        [row(f"A_STROKE_{i:02}", ["stroke_ischemic"], body_region="MOTOR") for i in range(30)]
        + [row("Z_STROKE_GAIT", ["stroke_ischemic"], body_region="GAIT")]
    )
    registry_db.commit()
    assert ids(select(registry_db, conditions=["stroke_ischemic"], regions=["GAIT"], limit=1)) == ["Z_STROKE_GAIT"]


def test_a_row_serving_more_of_the_case_outranks_the_alphabet(registry_db):
    registry_db.add_all(
        [row(f"A_STROKE_{i:02}", ["stroke_ischemic"]) for i in range(30)]
        + [row("Z_STROKE_BAL", ["stroke_ischemic", "balance_impairment"])]
    )
    registry_db.commit()
    assert ids(select(registry_db, conditions=["stroke_ischemic"], limit=1)) == ["A_STROKE_00"]
    assert ids(select(registry_db, conditions=["stroke_ischemic", "balance_impairment"], limit=2))[0] == "Z_STROKE_BAL"


def test_equal_rows_are_still_spread_across_the_named_regions(registry_db):
    registry_db.add_all(
        [row(f"A_STROKE_{i}", ["stroke_ischemic"], body_region="MOTOR") for i in range(6)]
        + [row("Z_STROKE_GAIT", ["stroke_ischemic"], body_region="GAIT"),
           row("Z_STROKE_BAL", ["stroke_ischemic"], body_region="BAL")]
    )
    registry_db.commit()
    found = ids(select(registry_db, conditions=["stroke_ischemic"], regions=["GAIT", "BALANCE", "MOTOR"], limit=3))
    assert {"Z_STROKE_GAIT", "Z_STROKE_BAL"} <= set(found)


# ── RG-4: the exercise catalogue is never sent to Call 1 ──────────────────────

def test_call_one_receives_no_exercise_names(registry_db):
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence
    from tests.bench.schema_double import SchemaDrivenProvider

    registry_db.add_all([row("BENCH-EX-0000", ["condition_term"], name="Distinctive Catalogue Name Alpha"),
                         row("BENCH-EX-0001", [], name="Distinctive Catalogue Name Beta")])
    registry_db.commit()
    seen = []

    def assess(request, value):
        seen.append(request)
        return candidate_hooks.assess(request, value)

    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, "assess_patient_context": assess})
    pipeline = CandidatePipeline(llm=provider, evidence_retriever=BenchEvidence(),
                                 exercise_repo=SqlExerciseRepo(registry_db),
                                 policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench")
    asyncio.run(pipeline.run(case_text="An adult needs help with a documented functional task.",
                             target_language="en", source_ids=["case_history"]))
    (request,) = seen
    sent = json.dumps([block.get("text") for block in request.system]) + request.user_message
    assert "Distinctive Catalogue Name" not in sent
    vocabulary = json.loads(request.user_message)["registry_vocabulary"]
    assert "condition_term" in vocabulary["conditions"]


# ── DB-6: one index read per job ──────────────────────────────────────────────

def test_vocabulary_and_pool_share_one_catalogue_read(registry_db):
    registry_db.add_all([row("A", ["alpha"], name="Task Alpha"), row("B", ["beta"], name="Task Beta")])
    registry_db.commit()
    repo = SqlExerciseRepo(registry_db)
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and "exercise_library" in statement:
            statements.append(statement)

    sa.event.listen(registry_db.get_bind(), "before_cursor_execute", capture)
    try:
        asyncio.run(repo.vocabulary())
        asyncio.run(repo.pool_for(specialties=[], condition_keywords=["alpha"],
                                  functional_targets=["Task Beta"], limit=40))
    finally:
        sa.event.remove(registry_db.get_bind(), "before_cursor_execute", capture)
    # One index snapshot for the whole job, plus the selected rows' full read.
    assert len(statements) == 2, statements


# ── RG-7: no registry row used, no registry row sent to Call 3 ───────────────

def test_the_verifier_gets_no_pool_when_the_plan_uses_no_registry_row():
    from tests.unit.test_verifier_context_is_what_the_artifact_rests_on import CANDIDATES, _pipeline

    rows, withheld = _pipeline()._verifier_candidates(
        CANDIDATES, {"phases": [{"exercises": [{"name": "Authored task", "exercise_id": None}]}]})
    assert rows == [] and withheld == len(CANDIDATES)


# ── RG-3: an authored exercise answers to the offered pool ────────────────────

def _offered():
    from tests.bench.fixtures import bench_pool

    stair, other = bench_pool(2)
    stair = replace(stair, exercise_id="GER_FALL_STAIR_TRAIN_001", canonical_name="Stair Negotiation Training (Falls)",
                    display_name_en="Stair Negotiation Training (Falls)",
                    display_name_ru="Тренировка ходьбы по лестнице (профилактика падений)",
                    aliases=["Stair safety training"])
    other = replace(other, exercise_id="GRIP_001", canonical_name="Grip Strengthening",
                    display_name_en="Grip Strengthening", display_name_ru="Укрепление хвата")
    return [stair, other]


def test_the_live_ru_stair_invention_is_flagged_against_the_row_its_pool_held():
    # 84b2265e authored "Тренировка лестницы с поручнем" with no reason and no dose.
    plan = {"phases": [{"exercises": [{"name": "Тренировка лестницы с поручнем", "exercise_id": None}]}]}
    from app.features.plan_generation.application.registry_gap import registry_gap_review

    (review,) = registry_gap_review(plan, _offered())
    assert review["path"] == "phases.0.exercises.0"
    assert review["problems"] == ["REGISTRY_GAP_REASON_MISSING", "OFFERED_REGISTRY_ROW_SIMILAR", "DOSE_MISSING"]
    assert review["similar_registry_ids"] == ["GER_FALL_STAIR_TRAIN_001"]


def test_a_justified_dosed_authored_exercise_with_no_similar_row_needs_no_review():
    plan = {"phases": [{"exercises": [{
        "name": "Мягкое растяжение мышц ног", "exercise_id": None, "sets": 2, "reps": 5,
        "registry_gap_reason": "В предложенных упражнениях нет растяжения мышц ног."}]}]}
    from app.features.plan_generation.application.registry_gap import registry_gap_review

    assert registry_gap_review(plan, _offered()) == []


def test_registry_exercises_are_not_reviewed_as_authored():
    from app.features.plan_generation.application.registry_gap import registry_gap_review

    plan = {"phases": [{"exercises": [{"name": "Stair", "exercise_id": "GER_FALL_STAIR_TRAIN_001"}]}]}
    assert registry_gap_review(plan, _offered()) == []


def test_name_similarity_is_registry_words_not_a_shared_generic_word():
    # A phrase sharing nothing distinctive with any offered row's names is not
    # similar to any (a one-word stem overlap such as ходьбе/ходьбы is not enough).
    from app.features.plan_generation.application.registry_gap import similar_offered_rows

    assert similar_offered_rows("Контролируемые повороты при ходьбе", _offered()) == []


def test_an_unoffered_registry_id_is_an_identity_fault_not_ai_content():
    from app.features.plan_generation.application.candidate_pipeline import (
        RegistryTranslationUnavailable,
        bind_media,
    )

    plan = {"phases": [{"exercises": [{"name": "Stale", "exercise_id": "NOT_OFFERED_001"}]}]}
    with pytest.raises(RegistryTranslationUnavailable):
        bind_media(plan, {row.exercise_id: row for row in _offered()}, "en")


def test_the_gap_reason_is_internal_and_travels_in_provenance():
    from app.features.plan_generation.domain.entities import Exercise

    exercise = Exercise.model_validate({"name": "Authored", "frequency": "daily", "notes": "",
                                        "registry_gap_reason": "No offered row covers this."})
    assert exercise.registry_gap_reason == "No offered row covers this."
    assert Exercise.model_validate({"name": "x", "registry_gap_reason": None}).registry_gap_reason == ""


def test_the_author_contract_requires_a_gap_reason_and_a_dose():
    from app.features.plan_generation.application.llm_functions import (
        AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT,
        plan_tool_schema,
    )

    exercise = plan_tool_schema()["properties"]["phases"]["items"]["properties"]["exercises"]["items"]
    assert "registry_gap_reason" in exercise["properties"]
    assert "registry_gap_reason" in AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT
    assert "Never author an exercise for a task an offered candidate already covers" in " ".join(
        AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT.split()
    )
    assert "author it anyway" not in AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT
    # SPEC-NO-INVENTED-EXERCISES: the memory permission is gone, a retrieved citation is required.
    assert "Never write an exercise from memory." in AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT
    assert "Author an exercise only when no offered row fits" not in AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT


@pytest.mark.parametrize("language,marker", [
    ("en", "written by the AI"), ("ru", "составлено ИИ"),
    ("uz", "sunʼiy intellekt"), ("uz-cyrl", "сунъий интеллект"),
])
def test_the_doctor_reads_the_review_in_the_plan_language(language, marker):
    from app.features.plan_generation.application.candidate_runner import c4_findings

    finding = {"kind": "ai_exercise_registry_review", "outcome": "DOCTOR_ATTENTION", "detail": "x",
               "paths": ["phases.0.exercises.1"],
               "problems": ["REGISTRY_GAP_REASON_MISSING", "OFFERED_REGISTRY_ROW_SIMILAR", "DOSE_MISSING"],
               "similar_registry_names": ["Registry Name In Plan Language"], "author_gap_reason": "",
               "subjects": {"phases.0.exercises.1": {"text": "Authored", "source": "plan"}}}
    (row,) = c4_findings([finding], language)
    assert row.code == "AI_EXERCISE_REGISTRY_REVIEW"
    assert marker in row.detail and "Registry Name In Plan Language" in row.detail
    assert row.claim_path == "phases.0.exercises.1"
