"""A plan with no monitoring, no clearance list and no emergency fields approves and delivers.

Owner decision (2026-10-01): the plan-level stop criteria, emergency action,
pre-start clearance list and home-monitoring section are retired. Approval no
longer demands the two emergency fields as "required parts of the plan", no
longer compiles a monitoring prescription, and the server's approval record
signs no monitoring block; delivery then verifies that record and does not
refuse a plan for an emptied section that no longer exists.
"""

from __future__ import annotations

import asyncio

from app.features.plan_generation.application.approval_use_case import ApprovePlanUseCase
from app.features.plan_generation.application.candidate_delivery import approve, may_deliver
from app.features.plan_generation.infrastructure.plan_writer import DELIVERY_APPROVAL_KEY
from tests.unit.test_approval_binds_the_reviewed_revision_and_answers_media import (
    ACK,
    _decision,
    _plan,
    _CurrentRepo,
    _Writer,
)
from tests.unit.test_candidate_delivery_path_gate import (
    _BOUND,
    _EXERCISE_ROWS,
    _PHASE_ROWS,
    _approve as _record_approval,
    _Db,
    _deliver,
    _result_json,
)

RETIRED = (
    "monitoring_parameters",
    "doctor_notes",
    "pre_clearance_criteria",
    "emergency_stop_criteria",
    "emergency_action",
)


def test_a_plan_without_the_retired_sections_is_approved():
    plan = _plan(video_url="https://v/x.mp4")
    for key in RETIRED:
        plan.pop(key, None)
    repo, writer = _CurrentRepo(plan), _Writer()

    out = asyncio.run(
        ApprovePlanUseCase(repo, writer).execute(
            _decision(repo, finding_dispositions=ACK, expected_edit_count=repo.rec.edit_count)
        )
    )

    assert out.status == "approved"
    assert writer.written is not None
    assert not set(RETIRED) & set(writer.written)


def test_the_approval_record_signs_no_monitoring_block_and_the_plan_delivers():
    db = _Db(_PHASE_ROWS, _EXERCISE_ROWS)
    stored = _record_approval(db, _result_json(bindings=_BOUND))
    block = stored[DELIVERY_APPROVAL_KEY]

    assert "monitoring" not in block
    assert "monitoring_schema_version" not in block
    _deliver(db, stored)  # the delivery guard verifies the record: no refusal


def test_delivery_is_not_refused_for_a_retired_section_withheld_before_the_retirement():
    from app.features.plan_generation.application.candidate_pipeline import artifact_signature

    artifact = {
        "disposition": "PROCEED",
        "subject": {"patient_id": 77, "clinic_id": 3},
        "plan": {"phases": [{"exercises": [{"name": "Sit to stand"}]}],
                 "safety_alerts": [{"alert": "a", "detail": "d"}]},
        # A legacy artifact may name withheld paths of the retired sections.
        "withheld_paths": ["emergency_action", "emergency_stop_criteria.0"],
        "media_bindings": [],
    }
    artifact["artifact_signature"] = artifact_signature(artifact)
    approved, approval = approve(artifact, doctor_id=7, approved_at="2026-10-01T00:00:00Z")

    decision = may_deliver(approved, approval)

    assert decision.permitted, decision.reasons
