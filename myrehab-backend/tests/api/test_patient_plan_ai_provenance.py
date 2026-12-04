"""Patient-facing AI provenance disclosure (SaMD transparency, audit §5).

The patient plan-detail API previously exposed ZERO provenance — a patient could
not tell their plan was AI-drafted and doctor-approved. `build_ai_provenance`
derives that disclosure from the plan itself. These tests pin the derivation for
every branch; no DB needed (pure function over a plan-like object).
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from app.api.endpoints.patient_plan_detail import AiProvenance, build_ai_provenance


def _plan(*, ai_raw, is_approved, approved_at=None):
    return SimpleNamespace(
        ai_raw_response=ai_raw, is_approved=is_approved, approved_at=approved_at
    )


def test_ai_drafted_and_doctor_approved_is_the_patient_facing_case():
    approved = datetime(2026, 3, 1, 9, 0, tzinfo=timezone.utc)
    prov = build_ai_provenance(
        _plan(ai_raw={"phases": []}, is_approved=True, approved_at=approved)
    )
    assert isinstance(prov, AiProvenance)
    assert prov.ai_assisted is True
    assert prov.doctor_approved is True
    assert prov.code == "ai_drafted_doctor_approved"
    assert prov.approved_at == approved.isoformat()


def test_ai_drafted_but_not_yet_approved():
    prov = build_ai_provenance(_plan(ai_raw={"x": 1}, is_approved=False))
    assert prov.ai_assisted is True and prov.doctor_approved is False
    assert prov.code == "ai_drafted_pending_review"
    assert prov.approved_at is None


def test_hand_authored_plan_is_not_claimed_ai_assisted():
    # No AI payload → must NOT assert AI authorship (honest disclosure).
    prov = build_ai_provenance(_plan(ai_raw=None, is_approved=True))
    assert prov.ai_assisted is False
    assert prov.code == "clinician_authored"


def test_empty_ai_payload_is_not_ai_assisted():
    prov = build_ai_provenance(_plan(ai_raw={}, is_approved=True))
    assert prov.ai_assisted is False
    assert prov.code == "clinician_authored"
