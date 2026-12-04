"""Maintained catalogue names must survive formatting without qualifier loss."""

# ruff: noqa: F811
import pytest

from tests.unit.test_registry_target_coverage import ids, pool, registry_db, row  # noqa: F401


@pytest.mark.parametrize(
    "name",
    [
        "Overground Gait Training (Neuro)",
        "Task Sequence [Seated]",
        "Reach / Return (Upper Limb)",
        "Supported O'Brien Task",
    ],
)
def test_exact_owned_name_is_searchable_without_losing_its_qualifier(registry_db, name):
    registry_db.add_all(
        [
            row("OWNED_EXACT", [], name=name),
            row("OTHER", [], name="Independent movement"),
        ]
    )
    registry_db.commit()
    assert ids(pool(registry_db, [name])) == ["OWNED_EXACT"]


def test_owned_punctuation_normalization_does_not_drop_extra_query_words(registry_db):
    registry_db.add(row("OWNED_EXACT", [], name="Overground Gait Training (Neuro)"))
    registry_db.commit()
    assert pool(registry_db, ["Overground Gait Training (Neuro) unsupported qualifier"]) == []
    assert pool(registry_db, ["Overground Gait Training (Cardiac)"]) == []
    assert pool(registry_db, ["Overground%"]) == []
    assert pool(registry_db, ["x'; DROP TABLE"]) == []


def test_an_inactive_catalogue_name_cannot_authorize_a_query(registry_db):
    item = row("INACTIVE", [], name="Formatting Probe (Inactive)")
    item.is_active = False
    registry_db.add(item)
    registry_db.commit()
    assert pool(registry_db, [item.canonical_name]) == []
    import asyncio

    from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo

    assert (
        item.canonical_name
        not in asyncio.run(SqlExerciseRepo(registry_db).vocabulary()).functional_targets
    )


def test_explicit_functional_target_survives_a_large_diagnosis_bucket(registry_db):
    import asyncio

    from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo

    registry_db.add_all(
        [row(f"DIAG_{i:03}", ["diagnosis"], name=f"Other task {i}") for i in range(80)]
        + [
            row("TARGET", ["diagnosis"], name="Required Functional Task (Adapted)"),
        ]
    )
    registry_db.commit()
    actual = asyncio.run(
        SqlExerciseRepo(registry_db).pool_for(
            specialties=["neuro"],
            condition_keywords=["diagnosis"],
            functional_targets=["Required Functional Task (Adapted)"],
            limit=40,
        )
    )
    assert len(actual) == 40 and actual[0].exercise_id == "TARGET"


def test_functional_names_reach_pipeline_and_its_repository(registry_db):
    import asyncio
    import json

    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo

    registry_db.add(row("TARGET", [], name="Functional Task Without Condition Metadata"))
    registry_db.commit()
    from app.features.plan_generation.policy.execution_contract import ExecutionContract

    pipeline = object.__new__(CandidatePipeline)
    pipeline._execution = ExecutionContract()
    pipeline._exercises = SqlExerciseRepo(registry_db)
    pipeline._pool_limit = 40
    vocabulary = asyncio.run(pipeline._vocabulary())
    # RG-4: exercise names are not vocabulary; the phrase is resolved by the repo.
    assert "functional_targets" not in vocabulary
    assert "Functional Task Without Condition Metadata" not in json.dumps(vocabulary)
    selected = asyncio.run(
        pipeline._registry_candidates(
            {
                "registry_targeting": {
                    "specialties": [],
                    "condition_keywords": [],
                    "body_regions": [],
                    "functional_targets": ["Functional Task Without Condition Metadata"],
                }
            }
        )
    )
    assert ids(selected) == ["TARGET"]


def test_functional_selection_preserves_scope_and_cannot_invent_fit(registry_db):
    import asyncio

    from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo

    active = row("ACTIVE", [], name="Unrelated Controlled Task", specialty="other")
    inactive = row("INACTIVE", [], name="Inactive Controlled Task")
    inactive.is_active = False
    registry_db.add_all([active, inactive])
    registry_db.commit()
    repo = SqlExerciseRepo(registry_db)

    def select(targets, limit=40):
        return asyncio.run(
            repo.pool_for(
                specialties=["neuro"],
                condition_keywords=[],
                functional_targets=targets,
                limit=limit,
            )
        )

    assert select(["Missing Controlled Task"]) == []
    assert select(["Inactive Controlled Task"]) == []
    assert select(["Unrelated% Controlled Task"]) == []
    assert select(["Unrelated Controlled Task extra qualifier"]) == []
    assert select(["Unrelated Controlled Task"], 0) == []
    selected = select(["Unrelated Controlled Task", "Unrelated Controlled Task"])
    # An explicitly requested identity is available for fit assessment even
    # outside the diagnosis specialty; this is not automatic plan binding.
    assert ids(selected) == ["ACTIVE"]
    assert selected[0].specialty == "other"


def test_functional_order_is_explicit_and_existing_diagnoses_keep_spare_capacity(registry_db):
    import asyncio

    from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo

    registry_db.add_all(
        [
            row("A", ["diagnosis"], name="Task Alpha"),
            row("B", [], name="Task Beta"),
            row("C", ["diagnosis"], name="Task Gamma"),
        ]
    )
    registry_db.commit()
    repo = SqlExerciseRepo(registry_db)

    def select(limit):
        return asyncio.run(
            repo.pool_for(
                specialties=[],
                condition_keywords=["diagnosis"],
                functional_targets=["Task Beta", "Task Gamma"],
                limit=limit,
            )
        )

    assert ids(select(1)) == ["B"]
    # The diagnosis bucket is ranked for the case: C also serves the "Task
    # Gamma" phrase, so it covers both targets in one slot; A fills next.
    assert ids(select(3)) == ["B", "C", "A"]


def test_existing_three_stage_pipeline_carries_functional_targets_to_author(
    registry_db, monkeypatch
):
    import asyncio
    import json

    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence
    from tests.bench.schema_double import SchemaDrivenProvider

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    # Per-need retrieval offers only rows with a stored instruction in the plan
    # language (RetrievalEligibility): a candidate is always deliverable with its
    # reviewed text. The legacy name match offered a row without one.
    registry_db.add(row("BENCH-EX-0000", [], name="Documented Functional Task",
                        instructions={"en": "Perform the documented functional task slowly and with control."}))
    registry_db.commit()
    seen = []

    def assess(request, value):
        # RG-4: no exercise catalogue reaches Call 1, in any block.
        sent = json.dumps([block.get("text") for block in request.system]) + request.user_message
        assert "REGISTRY_VOCABULARY_DATA" not in sent
        assert "Documented Functional Task" not in sent
        assert "functional_targets" not in json.loads(request.user_message)["registry_vocabulary"]
        # ONE WAY TO NAME A TASK (candidate 33): the wire no longer offers
        # registry_targeting.functional_targets; a documented task is a retrieval need
        # and the server searches the registry for it (exact/SQL -> lexical -> vector).
        assert "functional_targets" not in request.tool_schema["properties"]["registry_targeting"]["properties"]
        value = candidate_hooks.assess(request, value)
        value["retrieval_needs"] = [
            {"need_id": "n-task", "query": "Documented Functional Task", "origin_ids": ["case_history"]},
            {"need_id": "n-unknown", "query": "Unknown private authored target", "origin_ids": ["case_history"]},
        ]
        return value

    def author(request, value):
        candidates = json.loads(request.user_message)["registry_candidates"]
        seen.extend(x["registry_id"] for x in candidates)
        return candidate_hooks.author(request, value)

    provider = SchemaDrivenProvider(
        hooks={
            **candidate_hooks.HOOKS,
            "assess_patient_context": assess,
            "author_grounded_rehabilitation_plan": author,
        }
    )
    pipeline = CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=SqlExerciseRepo(registry_db),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    result = asyncio.run(
        pipeline.run(
            case_text="An adult needs help with a documented functional task.",
            target_language="en",
            source_ids=["case_history"],
        )
    )
    assert seen == ["BENCH-EX-0000"]
    assert [c.stage for c in provider.calls] == [
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
    ]
    decisions = {row["need_id"]: row for row in result.registry_targeting["need_decisions"]}
    assert decisions["n-task"]["decision"] == "REGISTRY" and decisions["n-task"]["registry_id"] == "BENCH-EX-0000"
    assert decisions["n-unknown"]["decision"] == "NO_INTERNAL_FIT" and decisions["n-unknown"]["registry_id"] is None
    # the legacy observation is not reported as if it had been made
    assert result.registry_targeting["functional_target_observations"]["scope"] == "per_need_retrieval"


def test_checkpoint_preserves_new_vocabulary_and_distinguishes_functional_pool(registry_db):
    import asyncio
    import json

    from app.features.plan_generation.infrastructure.candidate_checkpoint import (
        CheckpointExerciseRepo,
    )
    from app.features.plan_generation.infrastructure.exercise_repo import SqlExerciseRepo

    class Stored:
        def __init__(self):
            self.entries = {}

        async def read(self, key):
            return json.loads(json.dumps(self.entries.get(key)))

        async def write(self, key, value):
            self.entries[key] = json.loads(json.dumps(value))

    store = Stored()
    registry_db.add(row("TARGET", [], name="Checkpoint Functional Task"))
    registry_db.commit()
    wrapper = CheckpointExerciseRepo(SqlExerciseRepo(registry_db), store)
    vocabulary = asyncio.run(wrapper.vocabulary())
    assert vocabulary.functional_targets == ()  # RG-4: names are not vocabulary
    assert asyncio.run(wrapper.vocabulary()) == vocabulary
    old = asyncio.run(wrapper.pool_for(specialties=[], condition_keywords=[], limit=40))
    targeted = asyncio.run(
        wrapper.pool_for(
            specialties=[],
            condition_keywords=[],
            functional_targets=["Checkpoint Functional Task"],
            limit=40,
        )
    )
    assert old == [] and ids(targeted) == ["TARGET"]
    assert len(store.entries) == 3
    store.entries = {
        "registry:vocabulary": {
            "specialties": [],
            "body_systems": [],
            "body_regions": [],
            "conditions": [],
        }
    }
    assert asyncio.run(wrapper.vocabulary()).functional_targets == ()


def test_null_binding_does_not_claim_catalogue_absence_or_auto_bind_same_name(registry_db):
    from app.features.plan_generation.application.candidate_pipeline import bind_media

    registry_db.add(row("EXISTING", [], name="Same Maintained Name"))
    registry_db.commit()
    offered = pool(registry_db, ["Same Maintained Name"])
    assert ids(offered) == ["EXISTING"]
    plan = {"phases": [{"exercises": [{"name": "Same Maintained Name", "exercise_id": None}]}]}
    bound, bindings, _ = bind_media(plan, {r.exercise_id: r for r in offered}, "en")
    exercise = bound["phases"][0]["exercises"][0]
    assert exercise["exercise_id"] is None and exercise["video_url"] is None
    assert exercise["origin"] == "ai_suggested" and not exercise["has_video"]
    assert bindings[0]["reason"] == "no canonical registry entry is bound to this authored task"
    assert bindings[0]["media_state"] == "DOCTOR_MAY_ADD"
