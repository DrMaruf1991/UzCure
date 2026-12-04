"""RC-10: a second generation for one patient sees no artifact of the first.

The first plan's medication enters the chart as a pending source='ai_plan' row
at delivery. On 2026-09-07 the next three generations held on contradictions
against drugs only the first run had written (patient_context_snapshot.py:206-213).
Here both generations run their database path on PostgreSQL, and the second's
layer-1 input is composed by the worker's own functions from the durable job.
"""

from __future__ import annotations

import os

import pytest

from app.features.plan_generation.domain.entities import GeneratePlanCommand
from app.features.plan_generation.jobs.worker import (
    _candidate_case_text,
    _candidate_source_texts,
)
from app.models.patient_medication import PatientMedication
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.api.current_plan_fixture import review_fields
from tests.features.plan_generation.api.test_approval import (  # noqa: F401
    _TEST_CLINIC_ID,
    _TEST_PATIENT_ID,
    _cleanup_job,
    _cleanup_ledger,
    _disable_rate_limit,
    _seed_fk_targets,
    _seed_ledger_entry,
    _seed_current_job,
    client,
    db_session,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="Requires dedicated PostgreSQL",
    ),
]

# The one medication _synthetic_plan() prescribes (test_approval.py:96-104).
_FIRST_PLANS_DRUG = "paracetamol"


def test_a_second_generation_for_the_same_patient_sees_no_draft_of_the_first(
    client,  # noqa: F811
    db_session,  # noqa: F811
):
    ledger_uuid = _seed_ledger_entry(db_session)
    # A current-contract plan (four presentations of its master), approved
    # naming that master as the web app does: generation 1 reaches the patient.
    first_job = _seed_current_job(db_session, ledger_id=ledger_uuid)
    second_job = None
    try:
        # Generation 1 reaches the patient.
        approved = client.post(f"/api/plans/jobs/{first_job}/approve",
                               json={"expected_edit_count": 0, **review_fields(client, first_job)})
        assert approved.status_code == 201, approved.text
        delivered = client.post(f"/api/plans/{approved.json()['plan_id']}/deliver")
        assert delivered.status_code == 200, delivered.text
        drafts = (
            db_session.query(PatientMedication.drug_name)
            .filter(
                PatientMedication.patient_id == _TEST_PATIENT_ID,
                PatientMedication.clinic_id == _TEST_CLINIC_ID,
                PatientMedication.source == "ai_plan",
                PatientMedication.reconciliation_status != "reconciled",
            )
            .all()
        )
        assert [(name or "").casefold() for (name,) in drafts] == [_FIRST_PLANS_DRUG], (
            "the first plan must leave its draft in the chart, or this test proves nothing"
        )

        # Generation 2, same patient, same doctor.
        second = client.post(
            "/api/plans/jobs",
            json={
                "patient_id": _TEST_PATIENT_ID,
                "case_history_text": "Knee replacement six weeks ago. Walking with a frame. No new medicines. Wound healed, pain three out of ten, lives with family, goal is independent stairs and outdoor walking.",
                "output_language": "en",
            },
        )
        assert second.status_code == 202, second.text
        second_job = second.json()["job_id"]
        assert second_job != first_job and second.json().get("joined") is not True

        db_session.expire_all()
        payload = dict(db_session.get(PlanGenerationJob, second_job).request_payload)
        payload.pop("__trace_context", None)  # _run_job pops it too (worker.py:872)
        leaked = [
            source["source_id"]
            for source in payload["patient_context_snapshot"]["sources"]
            if _FIRST_PLANS_DRUG in str(source.get("text", "")).casefold()
        ]
        assert leaked == [], (
            f"the second generation's chart snapshot quotes the first plan: {leaked}"
        )

        # Exactly what layer 1 receives (worker.py:1256, 1457-1459).
        cmd = GeneratePlanCommand.model_validate(payload)
        assert _FIRST_PLANS_DRUG not in _candidate_case_text(cmd).casefold()
        assert not [
            source_id
            for source_id, text in _candidate_source_texts(cmd).items()
            if _FIRST_PLANS_DRUG in text.casefold()
        ]
    finally:
        if second_job is not None:
            _cleanup_job(db_session, second_job)
        _cleanup_job(db_session, first_job)
        _cleanup_ledger(db_session, ledger_uuid)
