"""External fallback keeps clinical verification without inventing catalogue identity."""

import asyncio
import copy
import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import (
    CandidatePipeline,
    registry_binding_problems,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider


def execute(*, pool_size, ids, refuse=None, cite=True):
    """`cite`: each exercise outside the registry names a RETRIEVED PMID in
    evidence_pmids (SPEC-NO-INVENTED-EXERCISES: an uncited one is withheld)."""
    repo = BenchExerciseRepo(pool=bench_pool(pool_size))
    original = copy.deepcopy(repo.pool)

    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"] = candidate_hooks.delivered_plan(ids)
        value["statements"] = [
            s for s in value["statements"] if not s["claim_path"].startswith("phases.")
        ]
        retrieved = [row["pmid"] for row in json.loads(req.user_message).get("evidence") or []]
        for exercise in value["plan"]["phases"][0]["exercises"]:
            if not exercise.get("exercise_id") and cite:
                exercise["evidence_pmids"] = retrieved[:1]
        return value

    def verify(req, value):
        result = candidate_hooks.verify(req, value)
        for row in result["verdicts"]:
            if row["claim_path"] == refuse:
                row.update(
                    verdict="INSUFFICIENT_INFORMATION",
                    repairable=False,
                    reason_codes=["PATIENT_APPLICABILITY_NOT_ESTABLISHED"],
                )
        return result

    provider = SchemaDrivenProvider(
        hooks={
            **candidate_hooks.HOOKS,
            "author_grounded_rehabilitation_plan": author,
            "verify_complete_artifact": verify,
        }
    )
    pipeline = CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=repo,
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(
        pipeline.run(
            case_text="Adult after knee surgery, walking with a frame.",
            target_language="en",
            source_ids=["case_history"],
        )
    )
    assert repo.pool == original, "external fallback must never insert a canonical exercise"
    return outcome, provider


@pytest.fixture(autouse=True)
def bounded_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


@pytest.mark.parametrize("pool_size", [0, 4])
def test_verified_external_only_plan_reaches_review_even_without_catalogue_match(pool_size):
    outcome, provider = execute(pool_size=pool_size, ids=[None])
    assert outcome.disposition == "PROCEED", outcome.failure
    assert len(provider.calls) == 3 and len(outcome.logical_stages) == 3
    exercise = outcome.artifact["plan"]["phases"][0]["exercises"][0]
    assert exercise["origin"] == "ai_suggested" and exercise["exercise_id"] is None
    assert exercise["media_state"] == "unavailable" and exercise["video_url"] is None
    assert outcome.media_bindings[0]["media_state"] == "DOCTOR_MAY_ADD"
    assert outcome.artifact["artifact_signature"]


def test_refused_canonical_leaf_is_removed_while_supported_external_survives():
    outcome, provider = execute(
        pool_size=4, ids=["BENCH-EX-0000", None], refuse="phases.0.exercises.0"
    )
    assert outcome.disposition == "PROCEED", outcome.failure
    assert len(provider.calls) == 3
    # CONTRACT CHANGED 2026-09-29 (staging jobs 00bdaa68, f877d26c): a
    # registry-bound exercise with a registry-supported dose that the verifier
    # could not support (UNSUPPORTED / INSUFFICIENT_INFORMATION / no verdict)
    # is delivered as a DRAFT with the author's advisory prose withheld, and
    # approval waits for the doctor's confirmation; it is no longer removed.
    # A refuted exercise (CONTRADICTED, mismatches, policy, not applicable),
    # an out-of-range dose, or a model-authored exercise is withheld as before.
    assert "phases.0.exercises.0" in outcome.artifact["exercise_drafts"]
    assert "phases.0.exercises.0" not in outcome.withheld_paths
    exercises = outcome.artifact["plan"]["phases"][0]["exercises"]
    assert len(exercises) == 2
    assert exercises[0]["origin"] == "registry" and exercises[1]["origin"] == "ai_suggested"


@pytest.mark.parametrize("pool_size", [0, 4])
def test_an_external_exercise_without_a_retrieved_citation_is_withheld(pool_size):
    """SPEC-NO-INVENTED-EXERCISES: never from memory; the server withholds it, not the verifier."""
    outcome, provider = execute(pool_size=pool_size, ids=[None], cite=False)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    assert outcome.artifact["plan"]["phases"][0]["exercises"] == []
    assert outcome.withheld_reasons.get("phases.0.exercises.0") == "registry:AUTHORED_EXERCISE_UNCITED"
    finding = next(f for f in outcome.findings if f.get("kind") == "authored_exercise_uncited_withheld")
    assert finding["outcome"] == "DOCTOR_ATTENTION" and finding["paths"] == ["phases.0.exercises.0"]
    assert len(provider.calls) == 3


def test_unsupported_external_only_plan_still_cannot_deliver():
    outcome, _ = execute(pool_size=0, ids=[None], refuse="phases.0.exercises.0")
    # The refused external exercise is never delivered. The plan around it is
    # (ledger HX L-06): the emptied phase is the doctor's to complete, and
    # approval refuses until it has an exercise.
    assert outcome.artifact is not None
    assert outcome.artifact["plan"]["phases"][0]["exercises"] == []
    assert "phases.0.exercises.0" in outcome.withheld_paths
    assert any(f.get("kind") == "phase_exercises_awaiting_doctor" for f in outcome.findings)


def test_forged_canonical_id_is_not_downgraded_to_external_fallback():
    outcome, provider = execute(pool_size=0, ids=["NEVER-OFFERED"])
    # Owner decision V2-N1: the forged id is withheld with a doctor finding,
    # never delivered as canonical or as external work; the phase it emptied
    # is the doctor's to complete (ledger HX L-06), within three logical calls.
    assert outcome.artifact is not None
    delivered = [e for p in outcome.artifact["plan"]["phases"] for e in p["exercises"]]
    assert all(e.get("exercise_id") != "NEVER-OFFERED" for e in delivered)
    assert not any(e.get("name") for e in delivered if e.get("origin") == "ai_suggested")
    kinds = {f.get("kind") for f in outcome.findings}
    assert {"unoffered_registry_exercise_withheld", "phase_exercises_awaiting_doctor"} <= kinds
    assert len(provider.calls) == 3


@pytest.mark.parametrize(
    "exercise",
    [
        {"origin": "registry", "exercise_id": None},
        {"origin": "ai_suggested", "exercise_id": "FORGED"},
        {"origin": "invented", "exercise_id": None},
    ],
)
def test_final_identity_integrity_refuses_inconsistent_binding(exercise):
    plan = {
        "verdict": "proceed",
        "phases": [{"exercises": [{**exercise, "media_state": "unavailable"}]}],
    }
    assert registry_binding_problems(plan)


def test_zero_exercises_remain_non_deliverable():
    assert registry_binding_problems({"verdict": "proceed", "phases": [{"exercises": []}]}) == [
        "the plan prescribes no exercise"
    ]


def test_external_identity_survives_projection_and_requires_doctor_and_media_review():
    from app.features.plan_generation.application.candidate_delivery import approve, may_deliver
    from app.features.plan_generation.application.candidate_runner import to_generation_outcome
    from app.features.plan_generation.infrastructure.plan_writer import _build_provenance_resolver

    outcome, _ = execute(pool_size=0, ids=[None])
    artifact = outcome.artifact
    assert not may_deliver(artifact, None).permitted
    approved, unanswered = approve(artifact, doctor_id=7, approved_at="2026-09-24T12:00:00Z")
    # RG-5: an unanswered media question never blocks; the doctor's approval does.
    assert may_deliver(approved, unanswered).permitted
    approved, reviewed = approve(
        artifact,
        doctor_id=7,
        approved_at="2026-09-24T12:00:00Z",
        media_confirmations={"phases.0.exercises.0": "accepted-without-video"},
    )
    assert may_deliver(approved, reviewed).permitted
    generated = to_generation_outcome(outcome, "en").plan
    public = generated.to_api_dict()
    provenance = generated.exercise_provenance()
    assert public["phases"][0]["exercises"][0]["origin"] == "ai_suggested"
    assert provenance[0]["exercise_id"] is None and provenance[0]["origin"] == "ai_suggested"
    public["__meta"] = {"exercise_provenance": provenance}
    resolve = _build_provenance_resolver(public)
    assert resolve(provenance[0]["phase_number"], 0, public["phases"][0]["exercises"][0]) == ""


def test_approval_use_case_preserves_external_identity_after_explicit_media_decision():
    from app.features.plan_generation.application.approval_use_case import ApprovePlanUseCase
    from tests.unit.test_approval_binds_the_reviewed_revision_and_answers_media import (
        ACK,
        _CurrentRepo,
        _Writer,
        _decision,
        _plan,
    )

    plan = _plan()
    exercise = plan["phases"][0]["exercises"][0]
    exercise.update(
        exercise_id=None, origin="ai_suggested", ai_suggested=True, media_state="unavailable"
    )
    plan["__meta"]["safety"]["media_bindings"][0]["registry_id"] = None
    repo, writer = _CurrentRepo(plan), _Writer()
    result = asyncio.run(
        ApprovePlanUseCase(repo, writer).execute(
            _decision(repo,
                finding_dispositions=ACK,
                expected_edit_count=2,
                media_accepted_without_video=("phases.0.exercises.0",),
            )
        )
    )
    assert result.status == "approved"
    written = writer.written["phases"][0]["exercises"][0]
    assert written["exercise_id"] is None and written["origin"] == "ai_suggested"
    assert written["media_state"] == "unavailable"


def test_sql_writer_and_patient_task_materializer_do_not_require_canonical_identity(monkeypatch):
    from datetime import date, datetime, timezone
    from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
    from tests.unit.test_the_signed_artifact_is_persisted_once import (
        _approve,
        _result,
        _signed,
        _plan_row_writes,
    )
    from tests.unit.test_patient_delivery_prescription_fidelity import _MaterializeDB

    external = {
        "name": "Verified external movement",
        "origin": "ai_suggested",
        "exercise_id": None,
        "ai_suggested": True,
        "media_state": "not_required",
        "sets": 2,
        "reps": 5,
        "days_per_week": 7,
        "frequency": "daily",
    }
    phase = {
        "phase_number": 1,
        "phase_name": "Early",
        "duration_days": 1,
        "duration": "1 day",
        "exercises": [external],
    }
    result = _result(_signed({"phases": [phase]}))
    result["phases"] = [phase]
    db = _approve(monkeypatch, result)
    inserted = [
        params for sql, params in db.committed if sql.startswith("INSERT INTO plan_exercises")
    ]
    assert len(inserted) == 1 and inserted[0]["exercise_id"] == ""
    assert all("INSERT INTO exercise_library" not in sql for sql, _ in db.committed)
    assert _plan_row_writes(db)[0]["phases"][0]["exercises"][0]["origin"] == "ai_suggested"
    tasks = _MaterializeDB(
        duration=1,
        exercises=[
            (
                71,
                external["name"],
                2,
                5,
                None,
                7,
                "daily",
                None,
                None,
                None,
                "Verified instructions",
                None,
            )
        ],
    )
    count = SqlPlanWriter(tasks)._materialize_phase1_tasks_from_db(
        plan_id=41,
        patient_id=1,
        clinic_id=3,
        anchor=date(2026, 9, 24),
        now=datetime(2026, 9, 24, tzinfo=timezone.utc),
    )
    assert count == 1 and tasks.daily_task_params[0]["plan_exercise_id"] == 71
    assert tasks.daily_task_params[0]["exercise_description"] == "Verified instructions"
