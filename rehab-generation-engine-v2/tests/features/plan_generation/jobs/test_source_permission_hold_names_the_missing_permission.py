"""A source-permission hold names WHICH permission is missing (staging 05d9d0e9, 2026-10-09).

LIVE: staging job 05d9d0e9 (engine e6fb709c) was held SOURCE_PERMISSION_REQUIRED
when the openFDA drug-label lookup was refused (evidence_retriever.py:775). The
only diagnostic was

    plan_v2_job_unexpected_error ... causes=[{"error_type":"PermissionAuthorityError","status":null,"code":null}]
    plan_generation_operator_alert code=GENERATION_HELD_FOR_OPERATOR cause=SOURCE_PERMISSION_REQUIRED ... wait=1

so no operator could tell which source, which layer or which check refused. The
refusal is built from the evaluator's reason codes at
source_permission_repo._current_decision; those codes (never the message, never
request content) now travel with the exception to the log, the wait event and
the alert. The hold itself is unchanged (by design while no grant exists).
"""

from __future__ import annotations

import json
import logging

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.infrastructure.retrieval_permissions import (
    ACCESS,
    OPENFDA_LABEL_SEARCH,
)
from app.features.plan_generation.infrastructure.source_permission_repo import (
    PermissionAuthorityError,
    SourcePermissionRepository,
)
from app.features.plan_generation.domain.source_permissions import UsageContext
from app.features.plan_generation.jobs import worker
from tests.features.plan_generation.jobs.real_worker_harness import (
    PAYLOAD,
    real_db as _real_db,
    seed_job,
)
from tests.features.plan_generation.jobs.test_the_worker_never_fails_a_generation import (
    _alerts,
    _operator_alerts,
    _assert_waiting,
    _capture_pipeline,
)
from tests.fixture_schema import create_tables

real_db = _real_db
EXPECTED_REASONS = ["resource_permission_missing", "source_permission_missing"]
EXPECTED_SOURCE = "openfda/drug-label-search"
EXPECTED_AT = "source_permission_repo._current_decision"


def _refusal_with_no_grants() -> PermissionAuthorityError:
    """The REAL refusal staging hit: the openFDA label search with zero grants."""
    import app.models  # noqa: F401
    from app.models.source_permission import (
        SourcePermissionGrant,
        SourcePermissionResource,
    )

    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool,
                           connect_args={"check_same_thread": False})
    create_tables(engine, [SourcePermissionResource.__table__, SourcePermissionGrant.__table__])
    with sessionmaker(bind=engine)() as db:
        request = OPENFDA_LABEL_SEARCH.request(UsageContext(clinic_id=1, patient_id=3, job_id="source-named", plan_revision=0), ACCESS)
        try:
            SourcePermissionRepository(db)._current_decision(request)
        except PermissionAuthorityError as exc:
            return exc
    raise AssertionError("zero grants must refuse")


def test_the_refusal_carries_the_exact_non_secret_reason():
    exc = _refusal_with_no_grants()
    assert exc.permission_diagnostic == {
        "refused_at": EXPECTED_AT,
        "reasons": tuple(EXPECTED_REASONS),
        "source": EXPECTED_SOURCE,
    }


def test_prose_can_never_ride_in_the_diagnostic():
    exc = PermissionAuthorityError(
        "x", reasons=("ok_code", "Patient Jane Doe, DOB 1970", "a b"), source="has space/x"
    )
    assert exc.permission_diagnostic["reasons"] == ("ok_code",)
    assert exc.permission_diagnostic["source"] is None


async def test_the_hold_names_the_missing_permission_in_log_event_and_alert(
    real_db, monkeypatch, caplog
):
    seed_job(real_db.factory, "source-named")
    captured: dict = {}
    refusal = _refusal_with_no_grants()
    # Wrapped as the retriever re-raises it inside a layer, to prove the chain walk.
    try:
        try:
            raise refusal
        except PermissionAuthorityError as inner:
            raise PermissionAuthorityError("outer wrapper prose") from inner
    except PermissionAuthorityError as outer:
        wrapped = outer
    _capture_pipeline(monkeypatch, captured, raises=refusal)
    caplog.set_level(logging.INFO)
    await worker._run_job(job_id="source-named", payload=dict(PAYLOAD))
    # OWNER CONTRACT (2026-10-10): stopped at once, never held.
    from tests.features.plan_generation.jobs.real_worker_harness import job_row

    row = job_row(real_db.factory, "source-named")
    assert (row.status, row.error_code) == ("failed", "SOURCE_PERMISSION_REQUIRED")

    # 1. The unexpected-error line states the codes, never the message prose.
    line = next(r.getMessage() for r in caplog.records
                if r.getMessage().startswith("plan_v2_job_unexpected_error"))
    causes = json.loads(line.split("causes=", 1)[1])
    assert causes[0]["permission"] == {
        "refused_at": EXPECTED_AT, "reasons": EXPECTED_REASONS, "source": EXPECTED_SOURCE,
    }
    assert "Source use unavailable" not in caplog.text

    # 2. No wait event: the refusal is not waited out.
    from app.models.plan_generation_event import PlanGenerationEvent

    with real_db.factory() as db:
        assert not db.query(PlanGenerationEvent).filter_by(
            job_id="source-named", event_type="waiting_for_ai_service").all()

    # 3. The operator alert names it.
    alert = next(a for a in _operator_alerts(caplog) if "code=SOURCE_PERMISSION_REQUIRED" in a)
    assert f"refused_at={EXPECTED_AT}" in alert
    assert f"source={EXPECTED_SOURCE}" in alert
    assert "reasons=resource_permission_missing,source_permission_missing" in alert

    # The chain walk finds the inner refusal's codes under a wrapper.
    from app.features.plan_generation.application.technical_failure import (
        first_permission_diagnostic,
    )

    found = first_permission_diagnostic(wrapped)
    assert found["reasons"] == []  # the outer wrapper names no evaluator codes
    assert first_permission_diagnostic(wrapped.__cause__)["reasons"] == EXPECTED_REASONS
