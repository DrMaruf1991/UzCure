"""
Doctor Plans endpoint tests.
Verifies plan save, plan retrieval, plan approval, and plan management
endpoints are correctly wired and accessible under "Doctor Plans" tag.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from app.api.endpoints import plan_save, plans, plan_approval
from app.models.doctor_patient import DoctorPatient
from app.models.patient import Patient
from app.models.plan_exercise import PlanExercise
from app.models.rehab_plan import RehabPlan
from fastapi import HTTPException


# ── Fake DB helpers ──────────────────────────────────────────────────────────


class _FakeQuery:
    def __init__(self, result=None):
        self._result = result if result is not None else []

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args):
        return self

    def with_for_update(self, *args, **kwargs):
        return self

    def limit(self, n):
        return self

    def offset(self, n):
        return self

    def distinct(self, *args):
        return self

    def group_by(self, *args):
        return self

    def count(self):
        return len(self._result) if isinstance(self._result, list) else 0

    def scalar(self):
        if isinstance(self._result, list):
            return len(self._result)
        return self._result

    def first(self):
        if isinstance(self._result, list):
            return self._result[0] if self._result else None
        return self._result

    def all(self):
        if isinstance(self._result, list):
            return self._result
        return [self._result] if self._result else []

    def update(self, values, **kwargs):
        return len(self._result) if isinstance(self._result, list) else 1


class _FakeDB:
    def __init__(self):
        self.added = []
        self.deleted = []
        self.committed = False
        self._query_results = {}
        self._next_id = 100

    def set_result(self, model, result):
        self._query_results[model] = result

    def query(self, *args):
        model = args[0] if args else None
        result = self._query_results.get(model, [])
        return _FakeQuery(result=result)

    def add(self, obj):
        self.added.append(obj)

    def delete(self, obj):
        self.deleted.append(obj)

    def commit(self):
        self.committed = True

    def rollback(self):
        pass

    def flush(self):
        for obj in self.added:
            if hasattr(obj, "id") and getattr(obj, "id", None) is None:
                setattr(obj, "id", self._next_id)
                self._next_id += 1

    def refresh(self, obj):
        pass

    def execute(self, *args, **kwargs):
        pass


def _make_patient(**kw):
    defaults = dict(
        id=1,
        user_id=10,
        clinic_id=1,
        first_name="Test",
        last_name="Patient",
        date_of_birth=None,
        primary_language="en",
    )
    defaults.update(kw)
    return SimpleNamespace(**defaults)


def _make_user(**kw):
    defaults = dict(id=10, role="doctor", full_name="Dr Test", is_active=True)
    defaults.update(kw)
    return SimpleNamespace(**defaults)


def _make_assignment(**kw):
    defaults = dict(doctor_id=10, patient_id=1, clinic_id=1)
    defaults.update(kw)
    return SimpleNamespace(**defaults)


def _make_plan(**kw):
    defaults = dict(
        id=1,
        patient_id=1,
        doctor_id=10,
        clinic_id=1,
        diagnosis="Stroke rehab",
        status="draft",
        version_number=1.0,
        is_current_version=True,
        is_approved=False,
        created_at=datetime.now(timezone.utc),
        red_flags=["Chest pain"],
        stop_criteria=["Stop if pain > 7"],
        ai_raw_response={},
        short_term_goals=None,
        long_term_goals=None,
        duration_weeks=8,
        total_phases=3,
        current_phase_number=1,
        plan_text=None,
        clinical_interpretation=None,
        guideline_references=None,
        engine_version=None,
        ai_provider=None,
        start_date=None,
        expected_end_date=None,
        delivered_at=None,
        planned_start_date=None,
        actual_start_date=None,
        original_start_date=None,
        schedule_shift_days=0,
        earliest_start_days=0,
        latest_start_days=14,
        delay_reason=None,
        delay_count=0,
        delay_notes=None,
        patient_can_self_delay=True,
        delay_approval_threshold_days=7,
        auto_alert_sent=False,
        is_paused=False,
        pause_reason=None,
        pause_notes=None,
        pause_count=0,
        paused_at=None,
        total_pause_days=0,
        max_pause_days=3,
        readiness_check_completed=False,
        readiness_check_passed=False,
        readiness_check_data=None,
        readiness_check_at=None,
        ramp_up_enabled=False,
        ramp_up_days=3,
        diagnosis_stage=None,
        duration_rationale=None,
        weight_bearing_status=None,
    )
    defaults.update(kw)
    return SimpleNamespace(**defaults)


def _make_exercise(**kw):
    defaults = dict(
        id=1,
        plan_id=1,
        exercise_id="EX001",
        exercise_name="Sit to Stand",
        exercise_description=None,
        target_area="Lower limb",
        video_url="https://example.com/vid.mp4",
        video_source=None,
        sets=3,
        reps=10,
        hold_seconds=None,
        frequency="daily",
        sort_order=100,
        is_active=True,
        precautions=None,
        stop_if_pain_exceeds=7,
        body_system=None,
        evidence_level=None,
    )
    defaults.update(kw)
    return SimpleNamespace(**defaults)


# ── Route existence tests ────────────────────────────────────────────────────


def _routes(router):
    return {(r.path, tuple(sorted(r.methods or []))) for r in router.routes}


def test_plans_router_has_my_endpoint():
    assert ("/my", ("GET",)) in _routes(plans.router)


def test_plans_router_has_active_endpoint():
    assert ("/my/active", ("GET",)) in _routes(plans.router)


def test_plans_router_has_patient_plans_endpoint():
    assert ("/patient/{patient_id}", ("GET",)) in _routes(plans.router)


def test_plans_router_has_no_disease_templates_endpoint():
    """Rewritten for S9 (2026-10-11): this test pinned GET /templates, six
    hardcoded disease templates with fixed durations (a disease-template engine
    the product principle forbids; no web or mobile caller). It is deleted."""
    assert ("/templates", ("GET",)) not in _routes(plans.router)


def test_plans_router_has_set_start_date():
    assert ("/{plan_id}/set-start-date", ("POST",)) in _routes(plans.router)


def test_plans_router_has_delay():
    assert ("/{plan_id}/delay", ("POST",)) in _routes(plans.router)


def test_plans_router_has_no_readiness_routes():
    # The readiness review was removed on 2026-10-01 (owner decision 2).
    paths = {path for path, _ in _routes(plans.router)}
    for removed in ("/{plan_id}/readiness-check", "/{plan_id}/readiness-decision",
                    "/doctor/readiness-reviews", "/{plan_id}/readiness-review"):
        assert removed not in paths, removed


def test_plans_router_has_pause():
    assert ("/{plan_id}/pause", ("POST",)) in _routes(plans.router)


def test_plans_router_has_resume():
    assert ("/{plan_id}/resume", ("POST",)) in _routes(plans.router)


def test_plans_router_has_schedule_status():
    assert ("/{plan_id}/schedule-status", ("GET",)) in _routes(plans.router)


def test_plans_router_has_doctor_config():
    assert ("/{plan_id}/doctor-config", ("PUT",)) in _routes(plans.router)


def test_plans_router_has_nudges():
    assert ("/nudges", ("GET",)) in _routes(plans.router)


def test_plan_save_router_has_save():
    """The route stays mounted so a stale client is told it is gone (410).
    Retired with POST /api/plans/save (S4, 2026-10-11): the legacy save path created
    plans outside every v2 gate and derived fall/bleeding risk by keyword; it now
    answers 410 (tests/api/test_legacy_plan_save_is_retired.py)."""
    assert ("/save", ("POST",)) in _routes(plan_save.router)


def test_plan_save_router_has_full_plan():
    assert ("/{plan_id}/full", ("GET",)) in _routes(plan_save.router)


def test_plan_save_router_has_clinical_summary():
    assert ("/{plan_id}/clinical-summary", ("GET",)) in _routes(plan_save.router)


def test_plan_approval_router_has_pending():
    assert ("/pending", ("GET",)) in _routes(plan_approval.router)


def test_plan_approval_router_has_validate():
    assert ("/validate/{plan_id}", ("GET",)) in _routes(plan_approval.router)


def test_plan_approval_router_has_approve_by_id():
    assert ("/{plan_id}/approve", ("POST",)) in _routes(plan_approval.router)


def test_plan_approval_router_has_reject():
    assert ("/{plan_id}/reject", ("POST",)) in _routes(plan_approval.router)


def test_plan_approval_router_has_no_legacy_approve():
    assert ("/approve", ("POST",)) not in _routes(plan_approval.router)


# ── plan_save logic tests ───────────────────────────────────────────────────


async def test_get_my_plans_returns_only_visible_statuses():
    db = _FakeDB()
    patient = _make_patient(user_id=10)
    approved_plan = _make_plan(status="approved")
    db.set_result(Patient, patient)
    db.set_result(RehabPlan, [approved_plan])

    user = _make_user(id=10)

    result = plans.get_my_rehab_plans(token_data=user, db=db, clinic_id=1)

    assert len(result) == 1
    assert result[0]["status"] == "approved"


async def test_get_my_plans_404_if_no_patient_profile():
    db = _FakeDB()
    db.set_result(Patient, None)

    with pytest.raises(HTTPException) as exc_info:
        plans.get_my_rehab_plans(token_data=_make_user(), db=db, clinic_id=1)
    assert exc_info.value.status_code == 404


async def test_get_active_plan_returns_no_active_when_none():
    db = _FakeDB()
    db.set_result(Patient, _make_patient(user_id=10))
    db.set_result(RehabPlan, None)

    result = plans.get_active_plan(token_data=_make_user(id=10), db=db, clinic_id=1)

    assert result["status"] == "no_active_plan"
    assert result["plan"] is None


async def test_get_patient_plans_rejects_unassigned_doctor():
    db = _FakeDB()
    db.set_result(DoctorPatient, None)

    with pytest.raises(HTTPException) as exc_info:
        plans.get_patient_plans_for_doctor(
            patient_id=1,
            current_user=_make_user(),
            db=db,
            clinic_id=1,
        )
    assert exc_info.value.status_code == 403


async def test_validate_plan_safety_passes_with_all_fields():
    plan = _make_plan(
        red_flags=["Chest pain"],
        stop_criteria=["Stop if pain > 7"],
        diagnosis_stage="acute",
        duration_rationale="Evidence-based 8 weeks",
    )
    exercise = _make_exercise(video_url="https://cdn.uzcure.com/video.mp4")

    result = plan_approval.validate_plan_safety(
        plan=plan,
        exercises=[exercise],
        db=_FakeDB(),
    )

    assert result.missing_red_flags is False


async def test_validate_plan_safety_does_not_flag_the_retired_red_flags():
    # Red flags were retired with the clearance section (2026-10-01): their
    # absence is the normal state of a three-layer plan (ledger L-39).
    plan = _make_plan(red_flags=None, stop_criteria=["Stop if pain > 7"])
    exercise = _make_exercise()

    result = plan_approval.validate_plan_safety(
        plan=plan,
        exercises=[exercise],
        db=_FakeDB(),
    )

    assert result.missing_red_flags is False
    assert not any(w.startswith("[CRITICAL]") for w in result.warnings)


async def test_validate_plan_safety_no_longer_flags_retired_stop_criteria():
    # The plan-level stop criteria were retired on 2026-10-01.
    plan = _make_plan(red_flags=["Chest pain"], stop_criteria=None)
    exercise = _make_exercise()

    result = plan_approval.validate_plan_safety(
        plan=plan,
        exercises=[exercise],
        db=_FakeDB(),
    )

    assert not hasattr(result, "missing_stop_criteria")
    assert not any("stop criteria" in w.lower() for w in result.warnings)


async def test_get_pending_plans_returns_wrapped_response():
    db = _FakeDB()
    db.set_result(DoctorPatient, [_make_assignment()])
    db.set_result(RehabPlan, [_make_plan(status="draft", is_approved=False, ai_provider="claude")])
    db.set_result(Patient, _make_patient())
    db.set_result(PlanExercise, [_make_exercise()])

    response = plan_approval.get_pending_plans(
        current_user=_make_user(),
        db=db,
        clinic_id=1,
    )

    assert isinstance(response, dict)
    assert "pending" in response
    assert isinstance(response["pending"], list)


async def test_get_plan_versions_handles_object_user():
    db = _FakeDB()
    db.set_result(DoctorPatient, [_make_assignment()])
    db.set_result(RehabPlan, [_make_plan(status="draft", is_approved=False)])

    response = plan_approval.get_plan_versions(
        patient_id=1,
        db=db,
        current_user=_make_user(),
        clinic_id=1,
    )

    assert isinstance(response, list)
    assert len(response) == 1
    assert response[0].plan_id == 1


async def test_create_new_version_copies_exercise_id():
    db = _FakeDB()
    original_plan = _make_plan(id=1, status="approved", is_approved=True, clinic_id=1)

    def _create_new_version(doctor_id):
        return _make_plan(
            id=None,
            status="draft",
            is_approved=False,
            is_current_version=True,
            version_number=1.1,
            clinic_id=1,
            patient_id=original_plan.patient_id,
            doctor_id=doctor_id,
        )

    original_plan.create_new_version = _create_new_version

    db.set_result(RehabPlan, original_plan)
    db.set_result(DoctorPatient, _make_assignment())
    db.set_result(
        # A real row: the version copy reads every column the model declares.
        PlanExercise, [PlanExercise(**vars(_make_exercise(plan_id=1, exercise_id="EX999", exercise_name="Copied EX")))]
    )

    response = plan_approval.create_new_version(
        plan_id=1,
        db=db,
        current_user=_make_user(),
        clinic_id=1,
    )

    assert response["success"] is True
    copied = [obj for obj in db.added if isinstance(obj, PlanExercise)]
    assert copied
    assert copied[0].exercise_id == "EX999"


async def test_full_plan_surfaces_evidence_citations():
    """F2/F4: GET /{plan_id}/full must carry the guideline citation + safety context
    from ai_raw_response so the doctor's saved-plan References control renders (not
    only the generation-time composer)."""
    db = _FakeDB()
    plan = _make_plan(
        ai_raw_response={
            "phases": [
                {
                    "phase_number": 1,
                    "phase_name": "Acute",
                    "exercises": [
                        {
                            "exercise_id": "KNEE_MENISC_QUAD_SET_001",
                            "name": "Quad Set",
                            "sets": 3,
                            "reps": 10,
                            "evidence_source": "ESSKA Meniscus Consensus 2016",
                            "evidence_level": "B",
                            "contraindications": "Extensor lag greater than 10 deg",
                            "precautions": "WB per surgeon",
                        }
                    ],
                }
            ]
        },
    )
    db.set_result(RehabPlan, plan)
    user = _make_user()  # id == plan.doctor_id -> owner, skips assignment check
    result = plan_save.get_full_plan(plan_id=1, current_user=user, db=db, clinic_id=1)
    ex = result["plan"]["phases"][0]["exercises"][0]
    assert ex["evidence_source"] == "ESSKA Meniscus Consensus 2016"
    assert ex["evidence_level"] == "B"
    assert ex["contraindications"] == "Extensor lag greater than 10 deg"
    assert ex["precautions"] == "WB per surgeon"
