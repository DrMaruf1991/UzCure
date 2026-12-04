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


CASE_TEXT = (
    "Complete patient-specific clinical history: sixty-eight year old man eight weeks after right "
    "total knee arthroplasty, walking with a cane, cleared for progressive strengthening."
)


async def _enqueue(db, body, *, snapshot=None, policy_error=None, plan_count=0):
    """POST /jobs through the real route; admission's own store is stubbed to
    run `prepare_payload` and answer as a fresh queued job (NEVER-FAIL e3/e4/d34)."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.features.plan_generation.infrastructure import configured_policy

    captured = {}

    async def enqueue_submission(db, *, prepare_payload, **_):
        payload, _hash = await prepare_payload()
        captured["payload"] = payload
        return SimpleNamespace(
            created=False, joined=False, reused=False, job_id="job-1", status="queued", payload=payload
        )

    def policy():
        if policy_error:
            raise policy_error
        return {"policy_version": "v1", "policy_hash": "a" * 64}

    assemble = AsyncMock(return_value=snapshot or {"captured_at": "t", "sources": []})
    with patch.object(routes, "assert_patient_access"), patch.object(
        routes, "_resolve_output_language",
        return_value=routes.LanguageResolution(PlanLanguage.UZ_CYRILLIC, "request"),
    ), patch.object(routes, "assemble_patient360_snapshot", assemble), patch.object(
        routes, "enqueue_submission", enqueue_submission
    ), patch.object(routes, "count_active_plans_for_patient", return_value=plan_count), patch.object(
        configured_policy, "admitted_policy_identity", policy
    ):
        answer = await routes.enqueue_plan_job(
            request=MagicMock(), body=body, response=Response(), idempotency_key=None,
            db=db, current_user=MagicMock(id=9), clinic_id=3,
        )
    return answer, captured["payload"], assemble


@pytest.mark.asyncio
async def test_a_document_from_another_patient_is_left_out_and_the_generation_is_queued() -> None:
    """NEVER-FAIL d34: no 422. The foreign or missing attachment is never read
    or sent; the job is queued without it and the doctor is told which."""
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    body = GeneratePlanRequestDTO(
        patient_id=172, document_id=44, case_history_text=CASE_TEXT, output_language="uz-cyrl"
    )
    answer, payload, assemble = await _enqueue(db, body)
    assert answer.status == "queued" and answer.documents_not_attached == [44]
    assert payload["document_id"] is None and "document_ids" not in payload
    assert payload["documents_not_attached"] == [44]
    assert assemble.await_args.kwargs["document_id"] is None
    assert assemble.await_args.kwargs["document_ids"] == []


@pytest.mark.asyncio
async def test_a_patient_at_the_plan_limit_is_still_generated_for() -> None:
    """NEVER-FAIL e4: the draft is generated; the doctor decides at approval,
    where the plan writer keeps the limit."""
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    body = GeneratePlanRequestDTO(patient_id=172, case_history_text=CASE_TEXT, output_language="uz-cyrl")
    answer, payload, _ = await _enqueue(db, body, plan_count=99)
    assert answer.status == "queued" and payload["patient_id"] == 172


@pytest.mark.asyncio
async def test_without_a_signed_policy_fresh_admission_refuses_before_snapshot(caplog) -> None:
    from app.core.exception_handler import AppException
    db = MagicMock()
    body = GeneratePlanRequestDTO(patient_id=172, case_history_text=CASE_TEXT, output_language="uz-cyrl")
    with caplog.at_level("ERROR"), pytest.raises(AppException) as caught:
        await _enqueue(db, body, policy_error=ValueError("SECRET approval hash details"))
    assert caught.value.status_code == 503
    assert caught.value.code == "CLINICAL_POLICY_NOT_APPROVED"
    assert "SECRET" not in str(caught.value.detail)
    db.commit.assert_not_called()
    assert "SECRET" not in caplog.text


@pytest.mark.asyncio
async def test_an_undecided_patient_label_line_is_withheld_not_refused() -> None:
    """NEVER-FAIL d34: an undecided ambiguous label line is withheld (never sent),
    the request queued; a line the doctor released is still sent as written."""
    from tests.unit.test_patient_label_ambiguity_plumbing import CASE, _snapshot
    from app.features.plan_generation.domain.patient_label_ambiguity import (
        admission_sources,
        ambiguous_label_keys,
    )

    db = MagicMock()
    keys = ambiguous_label_keys(admission_sources(CASE, _snapshot()))
    body = GeneratePlanRequestDTO(
        patient_id=1, case_history_text=CASE, output_language="en",
        release_ambiguous_label_lines=[keys[1]],
    )
    answer, payload, _ = await _enqueue(db, body, snapshot=_snapshot())
    assert answer.status == "queued"
    assert payload["withhold_ambiguous_label_lines"] == [keys[0]]
    assert payload["release_ambiguous_label_lines"] == [keys[1]]
    db.commit.assert_not_called()
