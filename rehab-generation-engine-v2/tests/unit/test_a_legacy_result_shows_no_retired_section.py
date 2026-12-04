"""A result stored before 2026-10-01 reaches no screen with a retired section.

Owner decision (contract item 2): RETIRED KEYS NEVER LEAVE THE SERVER. Job
results and plan rows written before the four sections were retired still carry
`monitoring_parameters`, `doctor_notes`, `pre_clearance_criteria`,
`emergency_stop_criteria` and `emergency_action` (five encrypted jobs on
staging). Every read path serves them stripped: the doctor's job poll and
`/jobs/{id}/original` (and so the screen's "Save a copy" export), `/plans/{id}/full`,
the patient's `/plans/my/current`, and the doctor's patient preview. Every
record that names a retired path goes with them: a legacy C4 finding, the
evidence row (`claim_provenance`) and the omission row about one, the
unverified wording and the review proposal held for one, a doctor's earlier
edit of one in the change history, and the monitoring rules a legacy approval
record signed.
The doctor's `__meta` no longer carries the generation telemetry only the
removed verification block read (contract item 4).

Every retired value below carries a SENTINEL; no read path may serve one.
"""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from tests.unit.test_doctor_review_survives_public_projection import _stored_public_plan

RETIRED = (
    "monitoring_parameters",
    "doctor_notes",
    "pre_clearance_criteria",
    "emergency_stop_criteria",
    "emergency_action",
)
SENTINELS = (
    "SENTINEL-MONITOR",
    "SENTINEL-NOTE",
    "SENTINEL-CLEARANCE",
    "SENTINEL-STOP",
    "SENTINEL-ACTION",
)


def _retired_sections() -> dict:
    return {
        "monitoring_parameters": [
            {"parameter": "heart_rate", "label": "SENTINEL-MONITOR", "min_value": 50, "max_value": 120}
        ],
        "doctor_notes": [{"text": "SENTINEL-NOTE", "section": "plan"}],
        "pre_clearance_criteria": ["SENTINEL-CLEARANCE"],
        "emergency_stop_criteria": ["SENTINEL-STOP"],
        "emergency_action": "SENTINEL-ACTION",
    }


def _legacy_job_result() -> dict:
    result = _stored_public_plan()
    result.update(_retired_sections())
    result["findings"] = [
        {"finding_id": "f-retired", "code": "UNVERIFIED_CLAIMS_WITHHELD", "claim_path": "emergency_action",
         "message_key": "finding.UNVERIFIED_CLAIMS_WITHHELD", "subject": "SENTINEL-ACTION"},
        {"finding_id": "f-kept", "code": "CLAIM_UNVERIFIED", "claim_path": "phases.0.goal",
         "message_key": "finding.CLAIM_UNVERIFIED", "subject": "kept finding"},
    ]
    result["claim_provenance"] = [
        {"claim_path": "emergency_action", "claim_text": "SENTINEL-ACTION", "grounding_source": "external_evidence"},
        {"claim_path": "monitoring_parameters.0", "claim_text": "SENTINEL-MONITOR", "grounding_source": "external_evidence"},
        {"claim_path": "phases.0.goal", "claim_text": "kept claim", "grounding_source": "patient_context"},
    ]
    result["omitted_sections"] = [
        {"section": "Home monitoring", "reason": "SENTINEL-MONITOR omission", "section_keys": ["monitoring_parameters"]},
        {"section": "pre_clearance_criteria", "reason": "SENTINEL-CLEARANCE omission"},
        {"section": "Diet", "reason": "kept omission", "section_keys": ["diet_plan"]},
    ]
    meta = result["__meta"]
    meta["edit_history"] = [
        {
            "revision": 1,
            "doctor_id": 9,
            "doctor_name": "Dr Test",
            "at": "2026-09-30T09:00:00+00:00",
            "changes": [
                {"op": "change", "path": "emergency_action", "before": "SENTINEL-ACTION", "after": "SENTINEL-ACTION"},
                {"op": "remove", "path": "doctor_notes.0", "before": {"text": "SENTINEL-NOTE"}},
                {"op": "change", "path": "phases.0.goal", "before": "Stand", "after": "Stand up"},
            ],
        },
        {
            "revision": 2,
            "doctor_id": 9,
            "doctor_name": "Dr Test",
            "at": "2026-09-30T09:30:00+00:00",
            "changes": [{"op": "add", "path": "emergency_stop_criteria.1", "after": "SENTINEL-STOP"}],
        },
    ]
    meta["artifact"]["doctor_review_proposals"] = {
        "emergency_stop_criteria.0": {"original_path": "emergency_stop_criteria.0", "proposal": "SENTINEL-STOP"},
        "safety_alerts.0": {"original_path": "safety_alerts.0", "proposal": "kept proposal"},
    }
    meta["artifact"]["safety_awaiting_doctor"] = {
        "emergency_stop_criteria.0": {"authored": "SENTINEL-STOP", "reason": "withheld", "verified": False},
        "safety_alerts.0": {"authored": {"alert": "kept alert", "detail": "d"}, "reason": "withheld", "verified": False},
    }
    meta["routing"] = {"plan_route": {"tier": "t1"}}
    meta["self_check"] = {"ok": True, "checked": ["language"]}
    meta["completed_at"] = "2026-09-30T10:00:00+00:00"
    meta.setdefault("safety", {}).update(
        complexity_class="complex",
        budget_drivers=["comorbidity"],
        evidence_pack_size=12,
        withheld_reasons={"emergency_action": "verify:UNSUPPORTED"},
        routing={"assess_patient_context": {"calls": 1}},
        gates=[{"gate": "content_authority", "decision": "applied"}],
    )
    return result


def _assert_nothing_retired(served) -> None:
    text = json.dumps(served, ensure_ascii=False, default=str)
    for sentinel in SENTINELS:
        assert sentinel not in text, sentinel
    body = served if isinstance(served, dict) else {}
    for key in RETIRED:
        assert key not in body, key


def test_the_doctors_job_read_and_original_serve_no_retired_section():
    from app.features.plan_generation.api.routes import _clinical_result_view

    legacy = _legacy_job_result()
    stored = deepcopy(legacy)
    view = _clinical_result_view(legacy)

    _assert_nothing_retired(view)
    assert [row["finding_id"] for row in view["findings"]] == ["f-kept"]
    assert [row["claim_path"] for row in view["claim_provenance"]] == ["phases.0.goal"]
    assert [row["reason"] for row in view["omitted_sections"]] == ["kept omission"]
    assert set(view["__meta"]["artifact"]["safety_awaiting_doctor"]) == {"safety_alerts.0"}
    assert set(view["__meta"]["artifact"]["doctor_review_proposals"]) == {"safety_alerts.0"}
    # Each revision still says who edited and when; only its changes to a
    # retired section are not served.
    history = view["__meta"]["edit_history"]
    assert [entry["revision"] for entry in history] == [1, 2]
    assert [change["path"] for change in history[0]["changes"]] == ["phases.0.goal"]
    assert history[1]["changes"] == []
    # Contract item 4: the removed verification block's telemetry stays stored.
    for key in ("routing", "completed_at"):
        assert key not in view["__meta"], key
    # The self-check is read as its doctor-safe projection (v2-api-contract gap 5).
    assert view["__meta"]["self_check"] == {"ok": True, "checked": ["language"], "violations": [], "awaiting_doctor": []}
    for key in ("complexity_class", "budget_drivers", "evidence_pack_size", "withheld_reasons", "routing"):
        assert key not in view["__meta"]["safety"], key
    assert view["__meta"]["safety"]["gates"] == [{"gate": "content_authority", "decision": "applied"}]
    # The stored record is untouched: operators still read it.
    assert legacy == stored


def test_the_full_plan_read_serves_no_retired_section_from_a_plan_row():
    from app.core.plan_normalizer import normalize_ai_plan_response
    from app.features.plan_generation.api.routes import operator_free_result

    row = {
        **_legacy_job_result(),
        "rehabilitation_plan": {"emergency_stop_criteria": ["SENTINEL-STOP"], "phases": []},
        "__delivery_approval": {
            "content_signature": "s" * 64,
            "monitoring": [{"parameter": "heart_rate", "label": "SENTINEL-MONITOR"}],
            "monitoring_schema_version": 2,
        },
    }
    served = operator_free_result(normalize_ai_plan_response(row))

    _assert_nothing_retired(served)
    assert served["__delivery_approval"] == {"content_signature": "s" * 64}


def test_the_patient_preview_serves_no_retired_section():
    from app.features.plan_generation.application.patient_projection import patient_preview

    preview = patient_preview(
        _legacy_job_result(),
        media_for=lambda path, exercise_id, exercise: (None, None, None),
        exercise_id_for=lambda phase_number, index, exercise: "EX-1",
        active_medications=set(),
    )

    _assert_nothing_retired(preview)
    for key in ("monitoring", "stop_criteria", "emergency_action"):
        assert key not in preview, key


def test_the_patients_own_plan_serves_no_retired_section():
    from app.api.endpoints import plans as plans_mod
    from app.schemas.plan import ActivePlanDetail, ActivePlanResponse

    import app.models  # noqa: F401  (every table the patient rows load eagerly)
    from app.db.database import Base
    from tests.conftest_sqlite_helper import create_all_sqlite_safe

    engine = create_engine("sqlite://")
    create_all_sqlite_safe(engine, Base)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        patient = Patient(user_id=701, clinic_id=3)
        db.add(patient)
        db.flush()
        raw = {
            "phases": [{"phase_number": 1, "phase_name": "Early", "goal": "Stand", "exercises": []}],
            "safety_alerts": [{"alert": "kept alert", "detail": "d"}],
            **_retired_sections(),
            "rehabilitation_plan": {"emergency_stop_criteria": ["SENTINEL-STOP"]},
        }
        db.add(
            RehabPlan(
                patient_id=patient.id, doctor_id=9, clinic_id=3, diagnosis="Knee osteoarthritis",
                status="delivered", is_approved=True, is_current_version=True, version_number=1.0,
                output_language="en", delivered_at=datetime.now(timezone.utc) - timedelta(days=1),
                ai_raw_response=raw, current_phase_number=1, total_phases=1,
            )
        )
        db.commit()

        result = plans_mod.get_current_patient_plan(
            token_data=SimpleNamespace(id=701), db=db, clinic_id=3, plan_id=None
        )
        wire = ActivePlanResponse.model_validate(result).model_dump(mode="json")
    finally:
        db.close()
        engine.dispose()

    assert result["plan"] is not None
    _assert_nothing_retired(result["plan"])
    _assert_nothing_retired(wire["plan"])
    for key in ("start_readiness_criteria", "readiness_check_completed", "readiness_check_passed"):
        assert key not in result["plan"], key
        assert key not in ActivePlanDetail.model_fields, key
