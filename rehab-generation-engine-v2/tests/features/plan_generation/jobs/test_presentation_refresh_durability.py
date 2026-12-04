"""Durable presentation refresh never resets quota or publishes stale master text."""

from datetime import datetime, timedelta, timezone
from copy import deepcopy
import importlib
import pytest
from tests.fixture_schema import create_tables


@pytest.fixture
def pg_factory(monkeypatch):
    """Sessions on the gate's PostgreSQL, one connection per session.

    A refresh dispatches its chunk/locale translations concurrently, and each
    reservation holds FOR UPDATE row locks through count + insert + commit. The
    shared jobs `factory` puts every session on one in-memory SQLite connection
    (StaticPool), where FOR UPDATE does nothing and concurrent threads corrupt one
    another's flushes, so it cannot model this path.
    """
    import os
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.db import database

    url = os.environ.get("TEST_DATABASE_URL", "")
    if not url.startswith("postgresql"):
        pytest.skip("concurrent presentation reservations need PostgreSQL row locks")
    engine = create_engine(url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", factory)
    yield factory
    engine.dispose()


@pytest.fixture
def refresh_db(pg_factory):
    factory = pg_factory
    from app.models.plan_generation_job import PlanGenerationJob
    from app.features.plan_generation.application.plan_presentations import (
        make_master,
        empty_presentations,
    )
    from tests.features.plan_generation.api.review_route_harness import plan

    PLAN = {k: v for k, v in plan().items() if k != "__meta"}
    PLAN["output_language"] = "en"

    repo = importlib.import_module(
        "app.features.plan_generation.infrastructure.presentation_refresh"
    )
    from app.models.plan_presentation_refresh import PlanPresentationRefresh

    with factory() as db:
        from tests._reference_rows import seed
        seed(db, clinics=[11], users=[7])
        db.commit()
        create_tables(db.bind, PlanPresentationRefresh)
        from app.models.llm_usage_log import LLMUsageLog

        create_tables(db.bind, LLMUsageLog)
        master = make_master(deepcopy(PLAN))
        result = {
            **master["plan"],
            "__meta": {
                "clinical_master": master,
                "plan_presentations": empty_presentations(master, "ru"),
            },
        }
        db.add(
            PlanGenerationJob(
                id="refresh-job",
                doctor_id=7,
                clinic_id=11,
                request_hash="refresh",
                request_payload={},
                status="succeeded",
                result_json=result,
            )
        )
        db.commit()
        yield repo, db, master


async def run_refresh(db, *args, **kwargs):
    """Run a refresh after ending this test session's transaction.

    On PostgreSQL the test's own reads (read_presentation_refresh takes FOR UPDATE)
    hold row locks until their transaction ends; awaiting the worker while holding
    them deadlocks it on its own job row.
    """
    from app.features.plan_generation.jobs.presentation_refresh import run_presentation_refresh

    db.commit()
    return await run_presentation_refresh(*args, **kwargs)


def admit(repo, db, master, key="first"):
    return repo.enqueue_presentation_refresh(
        db,
        job_id="refresh-job",
        clinic_id=11,
        doctor_id=7,
        expected_master_revision=master["revision"],
        idempotency_key=key,
    )


def test_same_master_cannot_reset_deadline_or_failed_operation(refresh_db):
    repo, db, master = refresh_db
    first = admit(repo, db, master)
    from app.features.plan_generation.application.dispatch_budget import MAX_PRESENTATION_CALLS

    assert first["status"] == "queued" and first["max_calls"] == MAX_PRESENTATION_CALLS
    assert admit(repo, db, master, "different-header")["operation_id"] == first["operation_id"]
    from app.models.plan_presentation_refresh import PlanPresentationRefresh

    row = db.get(PlanPresentationRefresh, first["operation_id"])
    row.status = "failed"
    row.error_code = "MOCK_FAILURE"
    db.commit()
    repeated = admit(repo, db, master, "third-header")
    assert repeated["status"] == "failed" and repeated["deadline_at"] == first["deadline_at"]


def test_wrong_clinic_or_master_cannot_admit(refresh_db):
    repo, db, master = refresh_db
    with pytest.raises(Exception) as caught:
        repo.enqueue_presentation_refresh(
            db,
            job_id="refresh-job",
            clinic_id=12,
            doctor_id=7,
            expected_master_revision=master["revision"],
            idempotency_key="x",
        )
    assert getattr(caught.value, "code", "") == "JOB_NOT_FOUND"
    with pytest.raises(Exception) as caught:
        repo.enqueue_presentation_refresh(
            db,
            job_id="refresh-job",
            clinic_id=11,
            doctor_id=7,
            expected_master_revision="0" * 64,
            idempotency_key="y",
        )
    assert getattr(caught.value, "code", "") == "STALE_MASTER_REVISION"


def test_expired_refresh_is_terminal_without_dispatch(refresh_db, monkeypatch):
    repo, db, master = refresh_db
    created = admit(repo, db, master)
    from app.models.plan_presentation_refresh import PlanPresentationRefresh

    row = db.get(PlanPresentationRefresh, created["operation_id"])
    # The deadline is immutable (v1191 trigger); time passes instead.
    after_deadline = row.deadline_at + timedelta(seconds=1)
    monkeypatch.setattr(repo, "_now", lambda: after_deadline)
    db.commit()
    assert repo.claim_presentation_refresh(db, operation_id=row.id, worker_id="worker") is None
    db.refresh(row)
    assert row.status == "expired"


def policy():
    from types import SimpleNamespace

    return SimpleNamespace(
        field_classification_map={},
        acute_disposition_rules={},
        classification_of=lambda key: "CLINICAL_REQUIRED",
        privacy_policy_for=lambda provider: SimpleNamespace(
            allowed_classifications={"CLINICAL_REQUIRED"}
        ),
    )


class WireFixture:
    """The provider side of an edit's propagation (presentation_propagation.py).

    One translation request names every changed sentence by entry ID with its
    target languages; one check request judges each of those translations. The
    answer is exactly what each request's schema names, as a strict provider
    returns it; the translations are synthetic locale markers in each locale's
    script (fixture_translation), never real translations.
    """

    def __init__(self, mutate=None):
        self.calls = []
        self.mutate = mutate

    async def call_with_tool(self, request):
        from types import SimpleNamespace
        from app.features.plan_generation.application.presentation_propagation import WIRE_KEY
        from app.features.plan_generation.infrastructure.fixture_provider import fixture_translation
        from app.features.plan_generation.infrastructure.wire_spend_budget import (
            reserve_wire_budget,
        )

        await reserve_wire_budget(
            input_tokens=100, output_tokens=100, cost_usd="0.01", model="fixture"
        )
        self.calls.append(request)
        import json

        source = json.loads(request.user_message)["source"]["entries"]
        language_of = {wire: language for language, wire in WIRE_KEY.items()}
        if request.generation_stage == "translate_plan_presentations":
            asked = request.tool_schema["properties"]["translations"]["properties"]
            answer = {
                "translations": {
                    entry: {
                        wire: (source[entry]["text"] if wire == "en"
                               else fixture_translation(source[entry]["text"], language_of[wire]))
                        for wire in targets["properties"]
                    }
                    for entry, targets in asked.items()
                }
            }
            if self.mutate:
                self.mutate()
        else:
            asked = request.tool_schema["properties"]["faithful"]["properties"]
            answer = {
                "faithful": {entry: {wire: True for wire in targets["properties"]}
                             for entry, targets in asked.items()},
                "issues": [],
            }
        return SimpleNamespace(
            tool_input=answer,
            input_tokens=100,
            output_tokens=100,
            estimated_cost_usd=0.01,
            cache_read_tokens=0,
            cache_creation_tokens=0,
            latency_ms=1,
            model="fixture",
            provider="fixture",
        )


async def test_worker_records_two_calls_and_publishes_only_same_master(refresh_db):
    repo, db, master = refresh_db
    operation = admit(repo, db, master)
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
    from app.models.plan_generation_job import PlanGenerationJob
    from app.models.plan_generation_call import PlanGenerationCall

    wire = WireFixture()
    assert await run_refresh(db, 
        operation["operation_id"],
        clinic_id=11,
        policy=policy(),
        llm=RecordingLLMProvider(wire),
        known_identifiers=(),
    )
    db.expire_all()
    read = repo.read_presentation_refresh(
        db,
        job_id="refresh-job",
        clinic_id=11,
        doctor_id=7,
        expected_master_revision=master["revision"],
    )
    # Propagating an edit is exactly two requests: one translation of every
    # changed sentence into every language, and one independent check.
    assert (
        read["status"] == "succeeded" and read["calls_recorded"] == 2 and read["cost_usd"] == 0.02
    )
    assert not read["cost_is_partial"]
    assert [c.generation_stage for c in wire.calls] == [
        "translate_plan_presentations", "verify_plan_presentations",
    ]
    result = db.get(PlanGenerationJob, "refresh-job").result_json
    assert result["__meta"]["clinical_master"] == master
    assert all(
        v["state"] == "READY"
        for v in result["__meta"]["plan_presentations"]["presentations"].values()
    )
    rows = db.query(PlanGenerationCall).filter_by(refresh_id=operation["operation_id"]).all()
    assert len(rows) == 2 and all(r.provider_observation_json["budget_reservation"] for r in rows)
    assert not await run_refresh(db, 
        operation["operation_id"],
        clinic_id=11,
        policy=policy(),
        llm=RecordingLLMProvider(wire),
        known_identifiers=(),
    )
    assert len(wire.calls) == 2


async def test_edit_during_translation_stops_verifier_and_never_overwrites_master(refresh_db):
    repo, db, master = refresh_db
    operation = admit(repo, db, master)
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
    from app.features.plan_generation.application.plan_presentations import (
        make_master,
        empty_presentations,
    )
    from app.models.plan_generation_job import PlanGenerationJob

    body = deepcopy(master["plan"])
    body["phases"][0]["exercises"][0]["instructions"] = "A different doctor instruction."
    newer = make_master(body)

    def mutate():
        job = db.get(PlanGenerationJob, "refresh-job")
        job.result_json = {
            **body,
            "__meta": {
                "clinical_master": newer,
                "plan_presentations": empty_presentations(newer, "ru"),
            },
        }
        db.commit()

    wire = WireFixture(mutate)
    assert not await run_refresh(db, 
        operation["operation_id"],
        clinic_id=11,
        policy=policy(),
        llm=RecordingLLMProvider(wire),
        known_identifiers=(),
    )
    db.expire_all()
    # The one translation request was sent before the edit; the check that
    # would follow it is refused for the stale master. No fidelity check is bought.
    assert [c.generation_stage for c in wire.calls] == ["translate_plan_presentations"]
    result = db.get(PlanGenerationJob, "refresh-job").result_json
    assert result["__meta"]["clinical_master"] == newer
    read = repo.read_presentation_refresh(
        db,
        job_id="refresh-job",
        clinic_id=11,
        doctor_id=7,
        expected_master_revision=master["revision"],
    )
    assert read["status"] == "stale" and read["calls_recorded"] == len(wire.calls)
    # Reserved before the edit but refused before the wire: never sent, never counted.
    from app.models.plan_generation_call import PlanGenerationCall
    outcomes = sorted(r.outcome for r in db.query(PlanGenerationCall).filter_by(refresh_id=operation["operation_id"]))
    assert outcomes.count("completed") == len(wire.calls)
    assert set(outcomes) - {"completed"} <= {"claim_lost"}


async def test_restart_replays_completed_translation_without_resetting_deadline(
    refresh_db, monkeypatch
):
    import asyncio

    repo, db, master = refresh_db
    operation = admit(repo, db, master)
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
    from app.models.plan_presentation_refresh import PlanPresentationRefresh

    original = repo.finish_presentation_refresh

    def die_before_publishing(db, ctx, views=None, **kwargs):
        # The worker dies after every call completed and before the result is
        # written: no call is in flight, so none is ambiguous.
        if views is not None:
            raise asyncio.CancelledError()
        return original(db, ctx, views=views, **kwargs)

    wire = WireFixture()
    with monkeypatch.context() as m:
        m.setattr(repo, "finish_presentation_refresh", die_before_publishing)
        with pytest.raises(asyncio.CancelledError):
            await run_refresh(db, 
                operation["operation_id"],
                clinic_id=11,
                policy=policy(),
                llm=RecordingLLMProvider(wire),
                known_identifiers=(),
            )
    db.expire_all()
    row = db.get(PlanPresentationRefresh, operation["operation_id"])
    assert row.status == "running" and len(wire.calls) == 2
    row.heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=41)
    db.commit()
    assert await run_refresh(db, 
        operation["operation_id"],
        clinic_id=11,
        policy=policy(),
        llm=RecordingLLMProvider(wire),
        known_identifiers=(),
    )
    db.expire_all()
    read = repo.read_presentation_refresh(
        db,
        job_id="refresh-job",
        clinic_id=11,
        doctor_id=7,
        expected_master_revision=master["revision"],
    )
    # Every completed call replays: nothing is sent twice.
    assert len(wire.calls) == 2 and read["calls_recorded"] == 2
    assert read["deadline_at"] == operation["deadline_at"]
    assert db.get(PlanPresentationRefresh, operation["operation_id"]).attempt_count == 2


async def test_unknown_pending_dispatch_is_not_reissued_after_restart(refresh_db):
    repo, db, master = refresh_db
    operation = admit(repo, db, master)
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_presentation_refresh import PlanPresentationRefresh

    row = db.get(PlanPresentationRefresh, operation["operation_id"])
    row.status = "running"
    row.heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=41)
    row.attempt_count = 1
    db.add(
        PlanGenerationCall(
            job_id="refresh-job",
            refresh_id=row.id,
            attempt_no=1,
            call_index=1,
            stage="translate_plan_presentations",
            prompt_sha="unknown",
            outcome="pending",
            reservation_token="pending-token",
        )
    )
    db.commit()
    wire = WireFixture()
    assert not await run_refresh(db, 
        row.id, clinic_id=11, policy=policy(), llm=RecordingLLMProvider(wire), known_identifiers=()
    )
    db.expire_all()
    read = repo.read_presentation_refresh(
        db,
        job_id="refresh-job",
        clinic_id=11,
        doctor_id=7,
        expected_master_revision=master["revision"],
    )
    assert not wire.calls and read["status"] == "failed" and read["cost_is_partial"]
    assert read["calls_recorded"] == 1
    assert admit(repo, db, master, "new-header")["status"] == "failed"


async def test_refresh_cannot_spend_beyond_original_generation_budget(refresh_db, monkeypatch):
    repo, db, master = refresh_db
    operation = admit(repo, db, master)
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
    from app.models.plan_generation_call import PlanGenerationCall

    monkeypatch.setenv("PLAN_GENERATION_MAX_COST_USD", "0.02")
    db.add(
        PlanGenerationCall(
            job_id="refresh-job",
            attempt_no=1,
            call_index=1,
            stage="assess_case",
            prompt_sha="prior",
            outcome="completed",
            input_tokens=10,
            output_tokens=10,
            estimated_cost_usd=0.02,
        )
    )
    db.commit()
    wire = WireFixture()
    assert not await run_refresh(db, 
        operation["operation_id"],
        clinic_id=11,
        policy=policy(),
        llm=RecordingLLMProvider(wire),
        known_identifiers=(),
    )
    assert not wire.calls
    db.expire_all()
    read = repo.read_presentation_refresh(
        db,
        job_id="refresh-job",
        clinic_id=11,
        doctor_id=7,
        expected_master_revision=master["revision"],
    )
    assert read["status"] == "failed" and read["calls_recorded"] == 0


def test_refresh_quota_cannot_fund_clinical_stages():
    from app.features.plan_generation.application import call_ledger
    from app.features.plan_generation.application.dispatch_budget import (
        _assert_physical_call_cap,
        PhysicalCallCapReached,
    )

    token = call_ledger._CONTEXT.set(None)
    try:
        call_ledger.begin("refresh-job", 1, physical_call_cap=5)
        call_ledger.current()["refresh_id"] = "refresh-operation"
        for stage in (
            "assess_patient_context",
            "author_grounded_rehabilitation_plan",
            "verify_complete_artifact",
        ):
            with pytest.raises(PhysicalCallCapReached):
                _assert_physical_call_cap(stage)
    finally:
        call_ledger._CONTEXT.reset(token)


def test_failed_reserved_usage_is_not_reported_as_measured_cost(refresh_db):
    repo, db, master = refresh_db
    operation = admit(repo, db, master)
    from app.models.plan_generation_call import PlanGenerationCall

    db.add(
        PlanGenerationCall(
            job_id="refresh-job",
            refresh_id=operation["operation_id"],
            attempt_no=1,
            call_index=1,
            stage="translate_plan_presentations",
            prompt_sha="unknown",
            outcome="cancelled",
            estimated_cost_usd=0.2,
            reservation_token="reserved",
        )
    )
    db.commit()
    read = repo.read_presentation_refresh(
        db,
        job_id="refresh-job",
        clinic_id=11,
        doctor_id=7,
        expected_master_revision=master["revision"],
    )
    assert read["cost_usd"] is None and read["cost_is_partial"]


@pytest.mark.parametrize("language", ["ru", "uz", "uz-cyrl"])
def test_refresh_cannot_publish_english_row_under_translated_key(refresh_db, language):
    from app.models.plan_generation_job import PlanGenerationJob
    from app.models.plan_presentation_refresh import PlanPresentationRefresh
    from app.features.plan_generation.application.plan_presentations import empty_presentations, presentation_texts, content_revision

    repo, db, master = refresh_db
    operation = admit(repo, db, master)
    ctx = repo.claim_presentation_refresh(db, operation_id=operation["operation_id"], worker_id="locale-guard")
    before = deepcopy(db.get(PlanGenerationJob, "refresh-job").result_json)
    views = empty_presentations(master, language)
    for lang in ("ru", "uz", "uz-cyrl"):
        texts = presentation_texts(master["plan"])
        views["presentations"][lang].update(state="READY", text_by_path=texts,
            revision=content_revision([master["revision"], lang, texts]))
    views["presentations"][language] = deepcopy(views["presentations"]["en"])
    assert repo.finish_presentation_refresh(db, ctx, views=views) is False
    db.expire_all()
    row = db.get(PlanPresentationRefresh, operation["operation_id"])
    assert row.status == "failed" and row.error_code == "PRESENTATION_REFRESH_INCOMPLETE"
    assert db.get(PlanGenerationJob, "refresh-job").result_json == before


def test_a_generations_own_master_is_never_refreshed(refresh_db):
    """IA-01: a refresh admitted for the master the generation itself produced
    was a paid translation outside the three calls. Refused, no operation row."""
    from sqlalchemy.orm.attributes import flag_modified

    from app.features.plan_generation.domain.errors import DomainError
    from app.models.plan_generation_job import PlanGenerationJob
    from app.models.plan_presentation_refresh import PlanPresentationRefresh

    repo, db, master = refresh_db
    job = db.get(PlanGenerationJob, "refresh-job")
    job.result_json = {**job.result_json, "__meta": {**job.result_json["__meta"],
                                                    "artifact": {"clinical_master": master}}}
    flag_modified(job, "result_json")
    db.commit()
    with pytest.raises(DomainError) as refused:
        admit(repo, db, master)
    assert refused.value.code == "PRESENTATION_REFRESH_NOT_ALLOWED"
    assert db.query(PlanPresentationRefresh).count() == 0


def test_a_doctor_edited_master_is_still_refreshed(refresh_db):
    """Positive control: the generation produced another master; this one is a
    doctor's edit, so its refresh is admitted."""
    from sqlalchemy.orm.attributes import flag_modified

    from app.models.plan_generation_job import PlanGenerationJob

    repo, db, master = refresh_db
    job = db.get(PlanGenerationJob, "refresh-job")
    job.result_json = {**job.result_json, "__meta": {**job.result_json["__meta"],
                                                    "artifact": {"clinical_master": {"revision": "generated-0"}}}}
    flag_modified(job, "result_json")
    db.commit()
    assert admit(repo, db, master)["status"] == "queued"
