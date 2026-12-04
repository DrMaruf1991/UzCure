"""No-network adapter regression anchored to the deployed metadata-loss probe."""

from tests._clock import patch_module_clock
import asyncio
import json
from types import SimpleNamespace

import httpx
import openai
import pytest

from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from tests.features.plan_generation.infrastructure.openai_stream_fakes import respond
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import (
    _Client,
    _request,
    _response,
)
from tests.fixture_schema import create_tables


@pytest.mark.asyncio
async def test_reported_tier_and_request_identity_survive_without_changing_request():
    response = _response({"required_value": "synthetic"})
    response.service_tier = "priority"
    response._request_id = "req_synthetic_observation_contract_probe"
    client = _Client(response)
    result = await OpenAILLMProvider(client=client, api_key="test").call_with_tool(_request())
    observation = getattr(result, "provider_observation", None)
    assert isinstance(observation, dict)
    assert observation["returned_service_tier"] == "priority"
    assert observation["provider_request_id"] == response._request_id
    assert observation["requested_service_tier_state"] == "omitted"
    assert observation["requested_service_tier"] is None
    assert observation["sdk_status"] == "returned"
    assert len(client.responses.calls) == 1
    assert "service_tier" not in client.responses.kwargs
    # Streamed since the degeneration watchdog (job f02805cf); the request
    # identity and served tier above still come from the terminal Response.
    assert client.responses.kwargs["stream"] is True
    assert result.tool_input == {"required_value": "synthetic"}
    assert all(
        observation[key] >= 0
        for key in ("preparation_ms", "sdk_await_ms", "postprocess_ms", "adapter_observation_ms")
    )


def test_precise_intervals_and_unknowns(monkeypatch):
    from app.features.plan_generation.infrastructure import provider_observation as mod

    clock = iter([1, 1.002, 1.042, 1.045])
    patch_module_clock(monkeypatch, mod, lambda: next(clock))
    observation = mod.ProviderObservation()
    observation.enter({})
    observation.returned(SimpleNamespace())
    data = observation.finish()
    assert [data[k] for k in mod._TIMES] == [2, 40, 3, 45]
    assert data["returned_service_tier_state"] == "missing"
    assert data["provider_request_id_state"] == "missing"


@pytest.mark.parametrize(
    "field,value",
    [
        ("returned_service_tier", ["priority"]),
        ("provider_request_id", "Authorization: sk-secret\r\n"),
        ("sdk_status", {}),
        ("preparation_ms", True),
        ("sdk_await_ms", float("nan")),
        ("postprocess_ms", float("inf")),
        ("adapter_observation_ms", -1),
    ],
)
def test_sanitizer_rejects_malformed_telemetry(field, value):
    from app.features.plan_generation.infrastructure.provider_observation import (
        sanitize_observation,
    )

    data = sanitize_observation(
        {"version": "provider-observation/1", field: value, "secret": "never copy"}
    )
    assert data[field] is None
    assert "secret" not in data
    assert "sk-secret" not in json.dumps(data)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["status", "connection", "timeout", "cancel"])
async def test_sdk_failure_metadata_does_not_replace_error_or_invent_usage(kind):
    request = httpx.Request("POST", "https://api.openai.com/v1/responses")
    errors = {
        "status": openai.APIStatusError(
            "private message",
            response=httpx.Response(503, request=request, headers={"x-request-id": "req_safe503"}),
            body=None,
        ),
        "connection": openai.APIConnectionError(request=request),
        "timeout": openai.APITimeoutError(request=request),
        "cancel": asyncio.CancelledError(),
    }
    error = errors[kind]
    calls = []

    async def create(**kwargs):
        calls.append(kwargs)
        raise error

    provider = OpenAILLMProvider(
        client=SimpleNamespace(responses=SimpleNamespace(create=create)), api_key="test"
    )
    with pytest.raises(BaseException) as caught:
        await provider.call_with_tool(_request())
    assert caught.value is error or (kind == "timeout" and caught.value.__cause__ is error)
    data = caught.value.provider_observation
    assert data["sdk_status"] == ("cancelled" if kind == "cancel" else "raised")
    assert data["postprocess_ms"] is None
    assert data["sdk_await_ms"] >= 0
    assert data["provider_request_id"] == ("req_safe503" if kind == "status" else None)
    assert not hasattr(caught.value, "usage")
    assert len(calls) == 1
    assert "private message" not in json.dumps(data)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["json", "incomplete", "restore"])
async def test_returned_response_failure_keeps_known_usage_and_observation(kind, monkeypatch):
    from app.features.plan_generation.infrastructure import openai_provider as mod

    response = _response({"required_value": "synthetic"})
    response.service_tier = "default"
    response._request_id = "req_postprocess"
    if kind == "json":
        response.output_text = "{"
    elif kind == "incomplete":
        response.status = "incomplete"
        response.incomplete_details = SimpleNamespace(reason="max_output_tokens")
    else:

        def fail(*args):
            raise ValueError("private details")

        monkeypatch.setattr(mod, "_restore_strict_optional_omissions", fail)
    with pytest.raises(Exception) as caught:
        await OpenAILLMProvider(client=_Client(response), api_key="test").call_with_tool(_request())
    assert caught.value.usage["output_tokens"] == 4639
    data = caught.value.provider_observation
    assert data["sdk_status"] == "returned"
    assert data["provider_request_id"] == "req_postprocess"
    assert data["postprocess_ms"] >= 0


@pytest.mark.asyncio
async def test_preflight_context_refusal_has_no_sdk_interval(monkeypatch):
    from app.features.plan_generation.infrastructure import openai_provider as mod
    from app.features.plan_generation.domain.errors import ContextOverflowError

    estimate = SimpleNamespace(
        fits=False,
        refusal_reason="too large",
        input_tokens=100,
        output_ceiling=100,
        input_limit_with_headroom=10,
        as_log_fields=lambda: {},
    )
    monkeypatch.setattr(mod, "_estimate_context", lambda **kwargs: estimate)
    client = _Client(_response({"required_value": "ok"}))
    with pytest.raises(ContextOverflowError) as caught:
        await OpenAILLMProvider(client=client, api_key="test").call_with_tool(_request())
    data = caught.value.provider_observation
    assert data["sdk_status"] == "not_entered"
    assert data["sdk_await_ms"] is None and data["postprocess_ms"] is None
    assert data["preparation_ms"] >= 0
    assert client.responses.calls == []


@pytest.mark.asyncio
async def test_parallel_calls_do_not_share_metadata():
    entered = asyncio.Event()

    async def create(**kwargs):
        value = kwargs["input"]
        if value == "first":
            entered.set()
            await asyncio.sleep(0.002)
        else:
            await asyncio.wait_for(entered.wait(), timeout=30)
        result = _response({"required_value": value})
        result._request_id = "req_" + value
        return respond(kwargs, result)

    from dataclasses import replace

    provider = OpenAILLMProvider(
        client=SimpleNamespace(responses=SimpleNamespace(create=create)), api_key="test"
    )
    results = await asyncio.gather(
        *(provider.call_with_tool(replace(_request(), user_message=v)) for v in ("first", "second"))
    )
    assert [r.provider_observation["provider_request_id"] for r in results] == [
        "req_first",
        "req_second",
    ]


def test_migration_is_single_head_and_matches_encrypted_column():
    from pathlib import Path
    from alembic.script import ScriptDirectory
    from app.core.encryption import EncryptedJSON
    from app.models.plan_generation_call import PlanGenerationCall

    repo = Path(__file__).resolve().parents[4]
    script = ScriptDirectory(str(repo / "alembic"))
    heads = script.get_heads()
    assert len(heads) == 1
    assert "v1138_provider_observation" in {revision.revision for revision in script.walk_revisions()}
    column = PlanGenerationCall.__table__.c.provider_observation_json
    assert column.nullable and isinstance(column.type, EncryptedJSON)


@pytest.mark.asyncio
async def test_serialized_sdk_request_matches_pre_observation_fixture():
    """Fixture captured from d17cbe68 before the observation change, with timeout=40."""
    from pathlib import Path

    expected = json.loads(
        (
            Path(__file__).resolve().parents[3] / "fixtures/provider_observation_sdk_kwargs.json"
        ).read_text(encoding="utf-8")
    )
    client = _Client(_response({"required_value": "synthetic"}))
    provider = OpenAILLMProvider(client=client, api_key="test")
    provider._timeout = 40
    await provider.call_with_tool(_request())
    # The deliberate wire changes since the fixture: the call is streamed, and
    # the request's stage (`clinical_interpretation`) is a retired stage whose
    # 61% reasoning prior was deleted with the retired-stage table (ledger
    # C3-7): it now gets the default 65% reserve, 8192 / 0.35 = 23406.
    # Every other serialized field is byte-identical to the captured request.
    expected = {**expected, "max_output_tokens": 23406}
    assert client.responses.kwargs == {**expected, "stream": True}
    bodies = []

    async def transport(request):
        bodies.append(request.content)
        return httpx.Response(
            200, json={"id": "resp_mock", "object": "response", "status": "completed", "output": []}
        )

    async with openai.AsyncOpenAI(
        api_key="test",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(transport)),
    ) as sdk:
        await sdk.responses.create(**expected)
        await sdk.responses.create(**client.responses.kwargs)
    streamed = json.loads(bodies[1])
    assert streamed.pop("stream") is True
    assert json.loads(bodies[0]) == streamed
    assert "service_tier" not in json.loads(bodies[0])


def _recorded_request():
    """Through the recorder the three-call contract applies (owner 2026-10-09): a
    retired stage such as `clinical_interpretation` is refused before dispatch,
    so the recorded call is the first generation call."""
    from dataclasses import replace

    return replace(_request(), generation_stage="assess_patient_context")


@pytest.mark.parametrize("kind", ["success", "timeout", "parse", "restore", "cancel"])
def test_actual_recorder_persists_encrypted_observation_in_existing_update(kind, monkeypatch, request):
    from sqlalchemy import event, text
    from app.db.database import SessionLocal, engine
    from app.features.plan_generation.application import call_ledger, spend_ledger
    from app.features.plan_generation.infrastructure import job_repo
    from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
    from app.models.plan_generation_call import PlanGenerationCall

    create_tables(engine, PlanGenerationCall)
    monkeypatch.setattr(job_repo, "claim_is_current", lambda *args, **kwargs: True)
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    response = _response({"required_value": "synthetic"})
    response._request_id = "req_persisted"
    response.service_tier = "priority"
    if kind == "parse":
        response.output_text = "{"
    if kind == "restore":
        from app.features.plan_generation.infrastructure import openai_provider

        def reject_local_restoration(*args):
            raise ValueError("synthetic local restoration failure")

        monkeypatch.setattr(
            openai_provider, "_restore_strict_optional_omissions", reject_local_restoration
        )

    async def create(**kwargs):
        if kind == "timeout":
            raise TimeoutError("synthetic")
        if kind == "cancel":
            raise asyncio.CancelledError()
        return respond(kwargs, response)

    provider = RecordingLLMProvider(
        OpenAILLMProvider(
            client=SimpleNamespace(responses=SimpleNamespace(create=create)), api_key="test"
        )
    )
    # The call row references its job (plan_generation_calls_generation_job_id_fkey,
    # enforced on PostgreSQL): the job exists before its first call, as in production.
    from app.models.plan_generation_job import PlanGenerationJob
    from tests._reference_rows import seed

    create_tables(engine, PlanGenerationJob)
    with SessionLocal() as session:
        seed(session, clinics=[3], users=[7])
        session.merge(PlanGenerationJob(
            id="observation-" + kind, doctor_id=7, clinic_id=3, request_payload={},
            request_hash="observation-" + kind, status="running",
        ))
        session.commit()

    def _remove_job():
        with SessionLocal() as session:
            session.query(PlanGenerationCall).filter_by(job_id="observation-" + kind).delete()
            session.query(PlanGenerationJob).filter_by(id="observation-" + kind).delete()
            session.commit()

    request.addfinalizer(_remove_job)
    spend_ledger.begin()
    call_ledger.begin("observation-" + kind, 1)
    event.listen(engine, "before_cursor_execute", capture)
    try:
        if kind == "success":
            result = asyncio.run(provider.call_with_tool(_recorded_request()))
        else:
            with pytest.raises(BaseException) as caught:
                asyncio.run(provider.call_with_tool(_recorded_request()))
            assert caught.value.provider_observation is not None
    finally:
        event.remove(engine, "before_cursor_execute", capture)
        call_ledger._CONTEXT.set(None)
    assert len([s for s in statements if s.lstrip().upper().startswith("INSERT")]) == 1
    # SQLite's writer reservation (call_recorder._take_sqlite_writer_reservation,
    # "UPDATE ... WHERE 0") is a lock that writes no row; only row writes count.
    updates = [s for s in statements
               if s.lstrip().upper().startswith("UPDATE") and not s.rstrip().upper().endswith("WHERE 0")]
    # Durable wire-budget reservation precedes the SDK. A call whose stream
    # OPENED also records the provider's request id on the pending row at that
    # moment (register RC-2: a hard kill never reaches the terminal update);
    # a call refused before any stream (timeout/cancel here) writes only the
    # reservation and the terminal update.
    opened_stream = kind in {"success", "parse", "restore"}
    assert len(updates) == (3 if opened_stream else 2)
    assert 'SET provider_observation_json=' in updates[0]
    if opened_stream:
        assert 'SET provider_observation_json=' in updates[1]
    with SessionLocal() as session:
        row = session.query(PlanGenerationCall).filter_by(job_id="observation-" + kind).one()
        observation = dict(row.provider_observation_json)
        reservation = observation.pop('budget_reservation')
        assert int(reservation['output_tokens']) > 0
        assert float(reservation['cost_usd']) > 0
        assert observation["version"] == "provider-observation/1"
        assert row.request_json["user_message"] == _request().user_message
        if kind in {"success", "parse", "restore"}:
            # The recorder adds explicit accounting lineage without modifying
            # or losing any of the adapter's independently observed fields.
            assert observation.pop("usage_basis") == "provider_reported"
        if kind == "success":
            assert observation == result.provider_observation
            assert row.response_json == result.tool_input
            assert row.outcome == "completed"
        elif kind == "timeout":
            # OM-3, R1-04: a dispatched request that timed out records its
            # reservation as spend and says so beside the provider's observation.
            assert observation.pop("usage_basis") == "reserved_estimate"
            assert observation == caught.value.provider_observation
            assert row.output_tokens == int(reservation["output_tokens"])
            assert float(row.estimated_cost_usd) == pytest.approx(float(reservation["cost_usd"]), abs=1e-6)
        else:
            assert observation == caught.value.provider_observation
            assert row.outcome != "completed"
            if kind == "restore":
                assert row.response_json == {"required_value": "synthetic"}
        ciphertext = session.execute(
            text("SELECT provider_observation_json FROM plan_generation_calls WHERE id=:id"),
            {"id": row.id},
        ).scalar_one()
        assert b"provider-observation" not in bytes(ciphertext)
        assert b"req_persisted" not in bytes(ciphertext)
        if kind == "cancel":
            assert row.input_tokens is None
        elif kind == "timeout":
            # OM-3, R1-04 (decided): no longer NULL -- the reserved estimate,
            # labelled (asserted above). A cancel is not a timeout and stays unknown.
            assert row.input_tokens == int(reservation["input_tokens"])
        else:
            assert row.output_tokens == 4639


def test_migration_upgrade_keeps_old_rows_unknown_and_downgrade_only_removes_observation():
    """Apply the real additive DDL to a disposable engine, never application tables."""
    import importlib.util
    from pathlib import Path
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = Path(__file__).resolve().parents[4] / "alembic/versions/v1138_provider_observation.py"
    spec = importlib.util.spec_from_file_location("observation_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE TABLE plan_generation_calls (id INTEGER PRIMARY KEY, response_json BLOB)"
            )
        )
        conn.execute(sa.text("INSERT INTO plan_generation_calls VALUES (1, X'616263')"))
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        assert (
            conn.execute(
                sa.text("SELECT provider_observation_json FROM plan_generation_calls")
            ).scalar_one()
            is None
        )
        migration.downgrade()
        assert [c["name"] for c in sa.inspect(conn).get_columns("plan_generation_calls")] == [
            "id",
            "response_json",
        ]
        assert (
            conn.execute(sa.text("SELECT response_json FROM plan_generation_calls")).scalar_one()
            == b"abc"
        )


@pytest.mark.asyncio
async def test_checkpoint_replay_does_not_repeat_historical_observation(monkeypatch):
    from app.features.plan_generation.infrastructure.candidate_checkpoint import (
        SqlCandidateCheckpoint,
    )

    original = await OpenAILLMProvider(
        client=_Client(_response({"required_value": "synthetic"})), api_key="test"
    ).call_with_tool(_request())
    checkpoint = object.__new__(SqlCandidateCheckpoint)

    async def no_row(record):
        return None

    monkeypatch.setattr(checkpoint, "reconcile", no_row)
    record = await checkpoint.completed({"key": "synthetic"}, original)
    assert "provider_observation" not in record["response"]

    async def transaction(fn, **_unlocked):  # DB-2: reads pass lock=False
        return fn(None, None, None)

    monkeypatch.setattr(checkpoint, "_transaction", transaction)
    replay = await checkpoint.response(record)
    assert replay.replayed and replay.provider_observation is None
    assert replay.latency_ms == 0 and replay.estimated_cost_usd == 0
    assert replay.tool_input == original.tool_input


@pytest.mark.asyncio
async def test_broken_optional_vendor_metadata_cannot_break_clinical_response():
    class BrokenMetadata:
        @property
        def service_tier(self):
            raise ValueError("private vendor content")

        @property
        def _request_id(self):
            raise ValueError("private vendor content")

    response = _response({"required_value": "synthetic"})
    data = BrokenMetadata()
    data.__dict__.update(response.__dict__)
    result = await OpenAILLMProvider(client=_Client(data), api_key="test").call_with_tool(
        _request()
    )
    assert result.tool_input == {"required_value": "synthetic"}
    assert result.provider_observation["returned_service_tier"] is None
    assert result.provider_observation["provider_request_id"] is None
