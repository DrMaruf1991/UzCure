"""Clinical finding prose belongs in encrypted artifacts, not plain errors."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.application.candidate_pipeline import CandidateOutcome
from app.features.plan_generation.application.candidate_runner import (
    CandidateTechnicalFailure,
    to_generation_outcome,
)
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.jobs.worker import _cause_chain, _forensic_trace


PRIVATE = "Synthetic private finding: identifier ZETA with left ankle symptoms."


def blocked():
    outcome = CandidateOutcome(disposition="BLOCK", artifact=None, failure="assessment_safety_hold")
    outcome.findings = [
        {"rule_kind": "MODEL_PROPOSED_DISPOSITION", "subject": PRIVATE,
         "detail": PRIVATE, "policy_rule_id": PRIVATE},
        {"rule_kind": "PRIVACY_FIELD_NOT_ALLOWED", "detail": "Disallowed identifier."},
    ]
    return outcome


def error_for(outcome):
    # C4 (P1-T9 round 3): a gate privacy BLOCK without an acute signal is a
    # technical stop, not "held for clinical review". What this file proves,
    # that finding prose stays out of plaintext diagnostics, is unchanged.
    with pytest.raises(CandidateTechnicalFailure) as caught:
        to_generation_outcome(outcome, "en")
    assert caught.value.code == "CANDIDATE_TECHNICAL_FAILURE:unknown_privacy_classification"
    return caught.value


def test_model_controlled_finding_fields_never_enter_plaintext_diagnostics():
    error = error_for(blocked())
    assert PRIVATE not in error.message
    assert PRIVATE not in _cause_chain(error)
    assert "MODEL_PROPOSED_DISPOSITION" in error.message
    assert _forensic_trace(error)["findings"][0]["detail"] == PRIVATE
    # Even a new/malformed rule kind is data, not an approved diagnostic code.
    outcome = blocked()
    outcome.findings[0]["rule_kind"] = PRIVATE
    error = error_for(outcome)
    assert PRIVATE not in error.message
    assert _forensic_trace(error)["findings"][0]["rule_kind"] == PRIVATE


@pytest.mark.asyncio
async def test_restrictive_block_persists_details_only_in_encrypted_trace():
    from app.db.database import Base
    from app.models.plan_generation_job import PlanGenerationJob
    from app.models.plan_generation_event import PlanGenerationEvent

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[PlanGenerationJob.__table__, PlanGenerationEvent.__table__])
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        with factory() as db:
            db.add(PlanGenerationJob(id="privacy-proof", patient_id=1, clinic_id=2, doctor_id=3,
                                    request_payload={}, request_hash="request", status="running", worker_id="owner"))
            db.commit()
            error = error_for(blocked())
            await SqlJobRepo(db).mark_failed(job_id="privacy-proof", worker_id="owner", code=error.code,
                                             message=error.message, detail=_cause_chain(error),
                                             failure_trace=_forensic_trace(error))
            raw = db.execute(text("SELECT status,error_message,error_detail,failure_trace_json FROM plan_generation_jobs WHERE id='privacy-proof'")).one()
            assert raw.status == "failed"
            assert PRIVATE not in raw.error_message
            assert PRIVATE not in raw.error_detail
            encrypted = raw.failure_trace_json
            assert PRIVATE.encode() not in (encrypted.encode() if isinstance(encrypted, str) else encrypted)
            db.expire_all()
            assert db.get(PlanGenerationJob, "privacy-proof").failure_trace_json["findings"][0]["detail"] == PRIVATE
    finally:
        engine.dispose()
