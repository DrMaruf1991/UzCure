"""Real registry condition keys must reach assessment without a disease alias table."""

import asyncio
import json

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import bundle_from_payload
from app.models.exercise_library import ExerciseLibrary
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_exercise_pool_reports_a_miss import repo as repo

# F-07: PostgreSQL through TEST_DATABASE_URL only; the imported `repo` fixture builds the registry
# in this module's scratch database (pg_scratch_database) and skips only without PostgreSQL.


def test_conditions_are_read_from_active_registry_rows_and_reach_assessment(repo, monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    repo._db.add_all(
        [
            ExerciseLibrary(
                exercise_id="NEW_ACTIVE",
                canonical_name="Registry row",
                specialty="msk",
                body_region="HAND",
                applicable_conditions=["new_registry_condition_v9", "post_tkr"],
                category="strength",
                is_active=True, approval_status="approved",
            ),
            ExerciseLibrary(
                exercise_id="NEW_INACTIVE",
                canonical_name="Inactive row",
                specialty="msk",
                body_region="HAND",
                applicable_conditions=["inactive_condition"],
                category="strength",
                is_active=False,
            ),
        ]
    )
    repo._db.commit()
    vocabulary = asyncio.run(repo.vocabulary())
    conditions = getattr(vocabulary, "conditions", ())
    assert "new_registry_condition_v9" in conditions
    assert "post_tkr" in conditions and len(conditions) == len(set(conditions))
    assert "inactive_condition" not in conditions
    selected = asyncio.run(
        repo.pool_for(
            specialties=["msk"],
            condition_keywords=["new_registry_condition_v9"],
            body_regions=[],
            limit=40,
        )
    )
    assert [row.exercise_id for row in selected] == ["NEW_ACTIVE"]
    observed = []

    def assess(request, value):
        observed.append(json.loads(request.user_message)["registry_vocabulary"])
        return candidate_hooks.assess(request, value)

    provider = SchemaDrivenProvider(
        hooks={**candidate_hooks.HOOKS, "assess_patient_context": assess}
    )
    pipe = CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=repo,
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    asyncio.run(
        pipe.run(
            case_text="Adult after knee surgery with restricted walking.",
            target_language="en",
            source_ids=["case_history"],
        )
    )
    assert observed and observed[0]["conditions"] == list(conditions)


def test_returned_condition_key_targets_registry_without_partial_token_broadening(repo):
    vocabulary = asyncio.run(repo.vocabulary())
    assert "rotator_cuff_repair" in getattr(vocabulary, "conditions", ())
    pool = asyncio.run(
        repo.pool_for(
            specialties=["msk"],
            condition_keywords=["rotator_cuff_repair"],
            body_regions=[],
            limit=40,
        )
    )
    assert {row.exercise_id for row in pool} == {"EX_SHLD_1", "EX_SHLD_2"}
    miss = asyncio.run(
        repo.pool_for(
            specialties=["msk"],
            condition_keywords=["rotator unrelated-token"],
            body_regions=[],
            limit=40,
        )
    )
    assert miss == []


def test_only_registry_membership_bypasses_free_text_noise_heuristics():
    from app.features.plan_generation.infrastructure.exercise_repo import _expand_condition_keywords

    assert _expand_condition_keywords(
        ["tbi", "crps_type1", "hba1c", "%%%%"], registry_conditions=("tbi", "crps_type1")
    ) == ["tbi", "crps type1"]
    assert _expand_condition_keywords(["tbi", "crps_type1", "hba1c"]) == []
