from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException, Response

from app.features.plan_generation.api import routes
from app.features.plan_generation.api.schemas import GeneratePlanRequestDTO
from app.features.plan_generation.domain import PlanLanguage


@pytest.mark.asyncio
async def test_enqueue_denies_unassigned_patient_before_disclosing_document_scope() -> None:
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    body = GeneratePlanRequestDTO(
        patient_id=172,
        document_id=44,
        case_history_text="Complete patient-specific clinical history: sixty-eight year old man eight weeks after right total knee arthroplasty, walking with a cane, cleared for progressive strengthening.",
        output_language="uz-cyrl",
    )

    with patch.object(
        routes,
        "_resolve_output_language",
        return_value=routes.LanguageResolution(PlanLanguage.UZ_CYRILLIC, "request"),
    ) as resolution:
        with pytest.raises(HTTPException) as exc:
            await routes.enqueue_plan_job(
                request=MagicMock(),
                body=body,
                response=Response(),
                idempotency_key=None,
                db=db,
                current_user=MagicMock(id=9),
                clinic_id=3,
            )

    assert exc.value.status_code == 403
    assert 'Access denied' in str(exc.value.detail)
    resolution.assert_not_called()


@pytest.mark.asyncio
async def test_enqueue_rejects_document_from_wrong_patient_or_clinic_after_patient_access() -> None:
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    # Patient access is mocked through below, so the enqueue route's plan-limit
    # gate is reached here. It counts plans; an unmodelled MagicMock count would
    # fail the comparison before the provenance check this test is about.
    db.query.return_value.filter.return_value.count.return_value = 0
    body = GeneratePlanRequestDTO(
        patient_id=172, document_id=44,
        case_history_text="Complete patient-specific clinical history: sixty-eight year old man eight weeks after right total knee arthroplasty, walking with a cane, cleared for progressive strengthening.", output_language='uz-cyrl',
    )
    doctor = MagicMock(id=9)
    with patch.object(routes, 'assert_patient_access') as access, patch.object(
        routes, '_resolve_output_language',
        return_value=routes.LanguageResolution(PlanLanguage.UZ_CYRILLIC, 'request'),
    ), patch.object(routes, 'assemble_patient360_snapshot') as snapshot:
        with pytest.raises(HTTPException) as exc:
            await routes.enqueue_plan_job(request=MagicMock(), body=body, response=Response(), idempotency_key=None,
                                          db=db, current_user=doctor, clinic_id=3)
    assert exc.value.status_code == 422
    assert "does not belong" in str(exc.value.detail)
    access.assert_called_once_with(db, doctor, 172, 3)
    snapshot.assert_not_called()
    db.commit.assert_not_called()


@pytest.mark.asyncio
async def test_enqueue_refuses_a_patient_with_no_free_plan_slot_before_spending_a_call() -> None:
    """The limit is knowable at enqueue, so it must not be met at plan_save.

    At 32188c53 the use case raised this at the `guards` step; the candidate
    pipeline replaced that file and no caller inherited the check. Left
    unguarded the doctor pays for a full authoring call and only then learns
    the patient had no slot — production enqueued patient 194 four times in
    one day that way.
    """
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    db.query.return_value.filter.return_value.count.return_value = 99
    body = GeneratePlanRequestDTO(
        patient_id=172,
        document_id=44,
        case_history_text="Complete patient-specific clinical history: sixty-eight year old man eight weeks after right total knee arthroplasty, walking with a cane, cleared for progressive strengthening.",
        output_language="uz-cyrl",
    )
    doctor = MagicMock(id=9)
    with patch.object(routes, "assert_patient_access"), patch.object(
        routes, "assemble_patient360_snapshot"
    ) as snapshot:
        with pytest.raises(routes.PlanLimitExceeded) as exc:
            await routes.enqueue_plan_job(
                request=MagicMock(),
                body=body,
                response=Response(),
                idempotency_key=None,
                db=db,
                current_user=doctor,
                clinic_id=3,
            )

    # The code the worker used to report from `guards`, so a client keyed on it
    # is unaffected by the move; 409 comes from the registered domain mapping.
    assert exc.value.code == "PLAN_LIMIT_EXCEEDED"
    snapshot.assert_not_called()
    db.commit.assert_not_called()
