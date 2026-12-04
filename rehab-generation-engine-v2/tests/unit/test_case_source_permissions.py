"""Admission and source authority must represent the same server-owned case."""

import pytest
from pydantic import ValidationError

from app.features.plan_generation.api.schemas import GeneratePlanRequestDTO
from app.features.plan_generation.domain.source_permissions import (
    PermissionObligations, PermissionRequest, UsageContext, evaluate_permission,
)
from app.features.plan_generation.infrastructure.retrieval_permissions import SourceIdentity, STORAGE


SOURCE = SourceIdentity("synthetic", "case-evidence", "record", "1", "https://fixture.invalid/record")
CASE = UsageContext(clinic_id=1, job_id="case-job", plan_revision=0)


def test_admitted_unlinked_case_has_explicit_case_source_scope():
    admitted = GeneratePlanRequestDTO(case_history_text=" ".join(["clinical"] * 25))
    assert admitted.patient_id is None
    request = SOURCE.request(CASE, STORAGE)
    assert request.use_scope == "case"
    assert request.context == CASE


def test_linked_patient_keeps_plan_source_scope():
    context = CASE.model_copy(update={"patient_id": 10})
    request = SOURCE.request(context, STORAGE)
    assert request.use_scope == "plan"
    assert request.context.patient_id == 10


@pytest.mark.parametrize("missing", ["clinic_id", "job_id", "plan_revision"])
def test_case_scope_requires_complete_identity(missing):
    material = CASE.model_dump()
    material[missing] = None
    with pytest.raises(ValidationError):
        SOURCE.request(UsageContext(**material), STORAGE)


def test_case_scope_cannot_disguise_a_linked_patient():
    material = SOURCE.request(CASE.model_copy(update={"patient_id": 10}), STORAGE).model_dump()
    material["use_scope"] = "case"
    with pytest.raises(ValidationError):
        PermissionRequest(**material)


def test_existing_context_receipt_serialization_is_unchanged():
    assert CASE.model_dump() == {
        "clinic_id": 1, "patient_id": None, "job_id": "case-job",
        "plan_revision": 0, "exercise_fingerprint": None,
    }


@pytest.mark.parametrize("scopes", [{"plan"}, {"clinic"}, {"shared"}, {"case"}])
def test_case_use_needs_explicit_reviewed_scope_in_both_grant_layers(scopes):
    from tests.unit.test_source_permissions import NOW, grant, request

    req = request(use_scope="case", context=CASE)
    grants = []
    for layer in ("source", "resource"):
        original = grant(layer)
        scope = original.scope.model_copy(update={"context": CASE})
        grants.append(original.model_copy(update={
            "scope": scope,
            "obligations": PermissionObligations(allowed_use_scopes=frozenset(scopes)),
        }))
    result = evaluate_permission(req, tuple(grants), now=NOW)
    assert result.state == ("allowed" if scopes == {"case"} else "obligations_unmet")
