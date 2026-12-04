"""
Plan Lifecycle Integration Tests
=================================
Tests the full plan lifecycle: generation -> save -> approval -> delivery.
Uses direct endpoint function calls with mocked DB (same pattern as existing tests).
No real API calls, no real database.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.endpoints import (
    plan_approval,
    plan_delivery,
    plan_exercises,
    plans,
)
from app.models.rehab_plan import RehabPlan
from app.models.plan_exercise import PlanExercise
from app.models.patient import Patient
from app.models.doctor_patient import DoctorPatient
from app.models.plan_delivery_confirmation import PlanDeliveryConfirmation
from app.models.baseline_assessment import BaselineAssessment


# ============================================================================
# MOCK CLASSES (same pattern as test_patient_mobile_endpoints.py)
# ============================================================================

class _FakeQuery:
    """Mock SQLAlchemy query object."""

    def __init__(self, result=None, db=None, model=None):
        self._result = result if result is not None else []
        self._db = db
        self._model = model
        self._filters = []
        self._limit_value = None
        self._offset_value = None

    def filter(self, *args, **kwargs):
        self._filters.extend(args)
        return self

    def populate_existing(self):
        return self

    def order_by(self, *args):
        return self

    def with_for_update(self, *args, **kwargs):
        return self

    def limit(self, value):
        self._limit_value = value
        return self

    def offset(self, value):
        self._offset_value = value
        return self

    def distinct(self, *args):
        return self

    def group_by(self, *args):
        return self

    def count(self):
        if isinstance(self._result, list):
            return len(self._result)
        return 0

    def scalar(self):
        return self._result if not isinstance(self._result, list) else len(self._result)

    def first(self):
        if isinstance(self._result, list):
            return self._result[0] if self._result else None
        return self._result

    def all(self):
        if isinstance(self._result, list):
            result = self._result
            if self._offset_value:
                result = result[self._offset_value:]
            if self._limit_value:
                result = result[:self._limit_value]
            return result
        return [self._result] if self._result else []

    def update(self, values, **kwargs):
        return len(self._result) if isinstance(self._result, list) else 1


class _FakeDB:
    """Mock database session."""

    def __init__(self):
        self.added = []
        self.deleted = []
        self.committed = False
        self.flushed = False
        self._query_results = {}
        self._refreshed = []
        self._next_id = 1000

    def query(self, *args):
        model = args[0] if args else None
        # Handle func.count() style queries
        if hasattr(model, "__name__") and model.__name__ == "count":
            return _FakeQuery(result=5, db=self, model=model)
        # db.query(Model.some_column) — map back to the parent mapped class
        # so tests can seed results keyed by the model. Only apply this for
        # single-arg queries; multi-arg (aggregate/projection) queries expect
        # tuple results and should stay empty unless seeded explicitly.
        if len(args) == 1:
            parent_class = getattr(model, "class_", None)
            lookup_key = parent_class if parent_class is not None else model
        else:
            lookup_key = model
        result = self._query_results.get(lookup_key, [])
        return _FakeQuery(result=result, db=self, model=lookup_key)

    def add(self, obj):
        self.added.append(obj)
        # Assign an auto-increment id if missing (simulates DB insert)
        if getattr(obj, "id", None) is None:
            obj.id = self._next_id
            self._next_id += 1

    def delete(self, obj):
        self.deleted.append(obj)

    def commit(self):
        self.committed = True

    def flush(self):
        self.flushed = True
        # Ensure all added objects have IDs (simulates flush assigning PKs)
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = self._next_id
                self._next_id += 1

    def refresh(self, obj):
        self._refreshed.append(obj)

    def rollback(self):
        pass

    def execute(self, *args, **kwargs):
        """Mock execute for raw SQL statements."""
        pass

    def set_result(self, model, result):
        self._query_results[model] = result


# ============================================================================
# HELPER: Simulate transition_to for SimpleNamespace mocks
# ============================================================================

def _make_transition_to(plan_ns):
    """Create a transition_to method that mirrors the real RehabPlan.transition_to logic."""
    VALID_TRANSITIONS = {
        "pending_approval": ["validated", "approved", "rejected", "blocked"],
        "draft": ["validated", "blocked", "rejected"],
        "draft_auto": ["draft", "validated", "blocked", "rejected"],
        "validated": ["approved", "rejected"],
        "approved": ["delivered", "expired"],
        "delivered": ["active", "expired"],
        "active": ["paused", "completed", "expired"],
        "paused": ["active", "expired"],
        "blocked": [],
        "rejected": ["draft"],
        "completed": ["expired"],
        "expired": [],
    }

    def transition_to(new_status: str, actor_id: int = None) -> bool:
        allowed = VALID_TRANSITIONS.get(plan_ns.status, [])
        if new_status not in allowed:
            return False

        now = datetime.now(timezone.utc)
        plan_ns.status = new_status
        plan_ns.updated_at = now

        if new_status == "validated":
            plan_ns.validated_at = now
        elif new_status == "approved":
            plan_ns.is_approved = True
            plan_ns.approved_at = now
            plan_ns.approved_by_id = actor_id
        elif new_status == "delivered":
            plan_ns.delivered_at = now
        elif new_status == "active":
            plan_ns.activated_at = now
            if not getattr(plan_ns, "actual_start_date", None):
                plan_ns.actual_start_date = now
            plan_ns.is_paused = False
        elif new_status == "paused":
            plan_ns.is_paused = True
            plan_ns.paused_at = now
            plan_ns.pause_count = (getattr(plan_ns, "pause_count", 0) or 0) + 1
        elif new_status == "completed":
            plan_ns.completed_at = now
        elif new_status == "rejected":
            plan_ns.is_approved = False

        return True

    return transition_to


# ============================================================================
# MOCK DATA FACTORIES
# ============================================================================

def _make_patient(id: int = 1, user_id: int = 100, clinic_id: int = 1, name: str = "Test Patient"):
    return SimpleNamespace(
        id=id,
        user_id=user_id,
        clinic_id=clinic_id,
        name=name,
        full_name=name,
        primary_language="en",
    )


def _make_doctor_user(id: int = 200, role: str = "doctor", clinic_id: int = 1):
    return SimpleNamespace(
        id=id,
        role=role,
        clinic_id=clinic_id,
        is_active=True,
        current_clinic=SimpleNamespace(id=clinic_id),
    )


def _make_admin_user(id: int = 300, role: str = "admin", clinic_id: int = 1):
    return SimpleNamespace(
        id=id,
        role=role,
        clinic_id=clinic_id,
        is_active=True,
        current_clinic=SimpleNamespace(id=clinic_id),
    )


def _make_patient_user(id: int = 100, role: str = "patient", clinic_id: int = 1):
    return SimpleNamespace(
        id=id,
        role=role,
        clinic_id=clinic_id,
        is_active=True,
        current_clinic=SimpleNamespace(id=clinic_id),
    )


def _make_plan(
    id: int = 1,
    patient_id: int = 1,
    doctor_id: int = 200,
    clinic_id: int = 1,
    status: str = "draft",
    is_approved: bool = False,
    version_number: float = 1.0,
    is_current_version: bool = True,
    diagnosis: str = "ACL tear - post-operative rehabilitation",
    ai_raw_response: dict = None,
    red_flags: list = None,
    stop_criteria: list = None,
    duration_rationale: str = "Evidence-based 12-week protocol",
    weight_bearing_status: str = "partial",
    total_phases: int = 3,
    current_phase_number: int = 1,
    duration_weeks: int = 12,
    ai_confidence_level: str = "85%",
    ai_provider: str = "claude",
    engine_version: str = "v9.1",
    delivered_at=None,
    plan_text: str = "Test plan text",
    created_at=None,
    short_term_goals=None,
    long_term_goals=None,
):
    now = datetime.now(timezone.utc)
    plan = SimpleNamespace(
        id=id,
        patient_id=patient_id,
        doctor_id=doctor_id,
        clinic_id=clinic_id,
        status=status,
        is_approved=is_approved,
        version_number=version_number,
        is_current_version=is_current_version,
        diagnosis=diagnosis,
        ai_raw_response=ai_raw_response or {},
        red_flags=red_flags if red_flags is not None else ["Sudden severe pain", "Loss of sensation"],
        stop_criteria=stop_criteria if stop_criteria is not None else ["Stop if pain exceeds 7/10"],
        duration_rationale=duration_rationale,
        weight_bearing_status=weight_bearing_status,
        total_phases=total_phases,
        current_phase_number=current_phase_number,
        duration_weeks=duration_weeks,
        ai_confidence_level=ai_confidence_level,
        ai_provider=ai_provider,
        engine_version=engine_version,
        delivered_at=delivered_at,
        plan_text=plan_text,
        created_at=created_at or now,
        updated_at=now,
        approved_at=None,
        approved_by_id=None,
        approval_checklist=None,
        clinical_interpretation=None,
        short_term_goals=short_term_goals or ["Reduce pain to 3/10"],
        long_term_goals=long_term_goals or ["Full range of motion"],
        guideline_references=[],
        start_date=now,
        expected_end_date=None,
        activated_at=None,
        validated_at=None,
        completed_at=None,
        actual_start_date=None,
        is_paused=False,
        paused_at=None,
        pause_count=0,
        pause_reason=None,
        pause_notes=None,
        total_pause_days=0,
        max_pause_days=3,
        delay_count=0,
        delay_reason=None,
        delay_notes=None,
        planned_start_date=None,
        original_start_date=None,
        schedule_shift_days=0,
        earliest_start_days=0,
        latest_start_days=14,
        patient_can_self_delay=True,
        delay_approval_threshold_days=7,
        ramp_up_enabled=False,
        ramp_up_days=3,
        readiness_check_completed=False,
        readiness_check_passed=False,
        readiness_check_data=None,
        readiness_check_at=None,
        auto_alert_sent=False,
    )
    # Attach transition_to by default
    plan.transition_to = _make_transition_to(plan)
    return plan


def _make_exercise(
    id: int = 1,
    plan_id: int = 1,
    exercise_name: str = "Straight Leg Raise",
    is_active: bool = True,
    video_url: str = "https://youtube.com/watch?v=abc123",
    video_status: str = "verified",
    sort_order: int = 0,
):
    return SimpleNamespace(
        id=id,
        plan_id=plan_id,
        exercise_id="ortho_knee_slr_001",
        exercise_name=exercise_name,
        exercise_description="Strengthen quadriceps",
        target_area="quadriceps",
        video_url=video_url,
        video_status=video_status,
        thumbnail_url="https://example.com/thumb.jpg",
        video_source="PhysioTools",
        video_evidence_level="A",
        sets=3,
        reps=10,
        hold_seconds=5,
        duration_minutes=15,
        frequency="daily",
        stop_if_pain_exceeds=7,
        precautions="Stop if sharp pain",
        contraindications=None,
        sort_order=sort_order,
        is_active=is_active,
        body_system="musculoskeletal",
        evidence_level="A",
    )


def _make_assignment(doctor_id: int = 200, patient_id: int = 1, clinic_id: int = 1):
    return SimpleNamespace(
        doctor_id=doctor_id,
        patient_id=patient_id,
        clinic_id=clinic_id,
    )


def _make_token_data(user_id: int = 100):
    return SimpleNamespace(id=user_id, sub=str(user_id))


def _make_baseline_assessment(patient_id: int = 1, medications: list = None, comorbidities: list = None):
    return SimpleNamespace(
        id=1,
        patient_id=patient_id,
        medications=medications or [],
        comorbidities=comorbidities or [],
        created_at=datetime.now(timezone.utc),
    )


def _make_delivery_confirmation(
    plan_id: int = 1,
    patient_id: int = 1,
    opened_at=None,
    acknowledged_at=None,
    read_time_seconds=None,
):
    return SimpleNamespace(
        id=1,
        plan_id=plan_id,
        patient_id=patient_id,
        delivered_at=datetime.now(timezone.utc),
        opened_at=opened_at,
        acknowledged_at=acknowledged_at,
        read_time_seconds=read_time_seconds,
        language_viewed=None,
        device_type=None,
    )


# ============================================================================
# A. PLAN SAVE FLOW
# ============================================================================

# TestPlanSave removed. Retired with POST /api/plans/save (S4, 2026-10-11): the legacy save path created
# plans outside every v2 gate and derived fall/bleeding risk by keyword; it now
# answers 410 (tests/api/test_legacy_plan_save_is_retired.py).

# ============================================================================
# B. PLAN APPROVAL FLOW
# ============================================================================

class TestPlanApprovalPending:
    """Tests for GET /api/plan-approval/pending endpoint."""

    async def test_pending_plans_returns_list(self):
        """Pending endpoint returns list of unapproved plans for doctor's patients."""
        db = _FakeDB()
        assignment = _make_assignment()
        plan = _make_plan(status="draft", is_approved=False)
        patient = _make_patient()
        exercises = [_make_exercise()]

        db.set_result(DoctorPatient, [assignment])
        db.set_result(RehabPlan, [plan])
        db.set_result(Patient, [patient])
        db.set_result(PlanExercise, exercises)

        doctor = _make_doctor_user()

        response = plan_approval.get_pending_plans(
            current_user=doctor,
            db=db,
            clinic_id=1,
        )

        assert "pending" in response
        assert len(response["pending"]) == 1
        assert response["pending"][0]["id"] == 1
        assert response["pending"][0]["status"] == "draft"

    async def test_pending_plans_no_assignments(self):
        """Pending returns empty when doctor has no assigned patients."""
        db = _FakeDB()
        db.set_result(DoctorPatient, [])

        doctor = _make_doctor_user()

        response = plan_approval.get_pending_plans(
            current_user=doctor,
            db=db,
            clinic_id=1,
        )

        assert response["pending"] == []


class TestPlanSafetyValidation:
    """Tests for GET /api/plan-approval/validate/{plan_id} endpoint."""

    async def test_validate_safe_plan(self):
        """Validate plan with all safety criteria met returns is_safe=True."""
        db = _FakeDB()
        plan = _make_plan(status="draft")
        exercises = [
            _make_exercise(id=1, exercise_name="Quad Set"),
            _make_exercise(id=2, exercise_name="Heel Slides"),
        ]

        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, exercises)
        db.set_result(DoctorPatient, [_make_assignment()])
        db.set_result(Patient, [_make_patient()])
        db.set_result(BaselineAssessment, [])

        doctor = _make_doctor_user()

        response = plan_approval.validate_plan(
            plan_id=1,
            db=db,
            current_user=doctor,
            clinic_id=1,
        )

        assert response.is_safe is True
        assert len(response.errors) == 0

    async def test_validate_plan_missing_red_flags(self):
        """A plan without red flags is valid: they are the legacy name of the
        emergency criteria retired with the clearance section on 2026-10-01."""
        db = _FakeDB()
        plan = _make_plan(status="draft", red_flags=[])
        exercises = [_make_exercise()]

        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, exercises)
        db.set_result(DoctorPatient, [_make_assignment()])
        db.set_result(Patient, [_make_patient()])
        db.set_result(BaselineAssessment, [])

        doctor = _make_doctor_user()

        response = plan_approval.validate_plan(
            plan_id=1,
            db=db,
            current_user=doctor,
            clinic_id=1,
        )

        assert response.is_safe is True
        assert len(response.errors) == 0
        assert not any("Red flags" in w or w.startswith("[CRITICAL]") for w in response.warnings)

    async def test_validate_plan_no_exercises(self):
        """Plan with no exercises is flagged as unsafe."""
        db = _FakeDB()
        plan = _make_plan(status="draft")

        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, [])
        db.set_result(DoctorPatient, [_make_assignment()])
        db.set_result(Patient, [_make_patient()])
        db.set_result(BaselineAssessment, [])

        doctor = _make_doctor_user()

        response = plan_approval.validate_plan(
            plan_id=1,
            db=db,
            current_user=doctor,
            clinic_id=1,
        )

        # Warn-Never-Block: an empty plan is a WARNING, not a hard block.
        assert response.is_safe is True
        assert len(response.errors) == 0
        assert any("no exercises" in w.lower() for w in response.warnings)

    async def test_validate_plan_without_stop_criteria_raises_no_warning(self):
        """The plan-level stop criteria were retired on 2026-10-01: their absence
        is the normal state and raises no warning."""
        db = _FakeDB()
        plan = _make_plan(status="draft", stop_criteria=[])
        exercises = [_make_exercise()]

        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, exercises)
        db.set_result(DoctorPatient, [_make_assignment()])
        db.set_result(Patient, [_make_patient()])
        db.set_result(BaselineAssessment, [])

        doctor = _make_doctor_user()

        response = plan_approval.validate_plan(
            plan_id=1,
            db=db,
            current_user=doctor,
            clinic_id=1,
        )

        assert response.is_safe is True
        assert len(response.errors) == 0
        assert not any("stop criteria" in w.lower() for w in response.warnings)

    async def test_validate_plan_not_found(self):
        """Validate non-existent plan returns 404."""
        db = _FakeDB()
        db.set_result(RehabPlan, [])

        doctor = _make_doctor_user()

        with pytest.raises(HTTPException) as exc_info:
            plan_approval.validate_plan(
                plan_id=999,
                db=db,
                current_user=doctor,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 404

    async def test_validate_plan_patient_role_rejected(self):
        """Patient role cannot validate plans."""
        db = _FakeDB()
        plan = _make_plan(status="draft")
        db.set_result(RehabPlan, [plan])

        patient_user = _make_patient_user()

        with pytest.raises(HTTPException) as exc_info:
            plan_approval.validate_plan(
                plan_id=1,
                db=db,
                current_user=patient_user,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 403

    async def test_validate_plan_exercises_without_videos(self):
        """Exercises missing video demonstrations are flagged."""
        db = _FakeDB()
        plan = _make_plan(status="draft")
        exercises = [
            _make_exercise(id=1, video_url="", video_status=None),
            _make_exercise(id=2, video_url=None, video_status=None),
        ]

        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, exercises)
        db.set_result(DoctorPatient, [_make_assignment()])
        db.set_result(Patient, [_make_patient()])
        db.set_result(BaselineAssessment, [])

        doctor = _make_doctor_user()

        response = plan_approval.validate_plan(
            plan_id=1,
            db=db,
            current_user=doctor,
            clinic_id=1,
        )

        assert len(response.exercises_without_videos) >= 1


class TestPlanApprove:
    """Tests for POST /api/plan-approval/{plan_id}/approve endpoint."""

    def _make_complete_checklist(self):
        return plan_approval.SimpleApprovalRequest(
            checklist=plan_approval.ApprovalChecklist(
                videos_verified=True,
                progression_defined=True,
                red_flags_defined=True,
                contraindications_reviewed=True,
                duration_appropriate=True,
                goals_measurable=True,
                safety_warnings_reviewed=True,
            ),
            clinical_notes="Reviewed and approved.",
        )

    async def test_approve_validated_plan(self, monkeypatch):
        """Approve a validated plan succeeds with complete checklist."""
        db = _FakeDB()
        plan = _make_plan(status="validated", is_approved=False)
        exercises = [_make_exercise()]

        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, exercises)
        db.set_result(DoctorPatient, [_make_assignment()])
        db.set_result(Patient, [_make_patient()])
        db.set_result(BaselineAssessment, [])

        # Mock TaskSchedulerService to prevent real task generation
        monkeypatch.setattr(
            plan_approval, "TaskSchedulerService",
            lambda db: SimpleNamespace(generate_on_approval=lambda plan_id: {"tasks_created": 5}),
        )

        doctor = _make_doctor_user()
        request = self._make_complete_checklist()

        response = plan_approval.approve_plan_by_id(
            plan_id=1,
            request=request,
            db=db,
            current_user=doctor,
            clinic_id=1,
        )

        assert response["success"] is True
        assert response["plan_id"] == 1
        assert plan.is_approved is True
        assert plan.status == "approved"

    async def test_approve_already_approved_plan(self):
        """Approve an already-approved plan returns 400."""
        db = _FakeDB()
        plan = _make_plan(status="approved", is_approved=True)

        db.set_result(RehabPlan, [plan])
        db.set_result(DoctorPatient, [_make_assignment()])

        doctor = _make_doctor_user()

        with pytest.raises(HTTPException) as exc_info:
            plan_approval.approve_plan_by_id(
                plan_id=1,
                request=None,
                db=db,
                current_user=doctor,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 400

    async def test_approve_without_videos_verified_warns_but_approves(self, monkeypatch):
        """Approval still succeeds when videos are pending; warning is returned."""
        db = _FakeDB()
        plan = _make_plan(status="validated", is_approved=False)
        exercises = [_make_exercise()]

        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, exercises)
        db.set_result(DoctorPatient, [_make_assignment()])
        db.set_result(Patient, [_make_patient()])
        db.set_result(BaselineAssessment, [])

        monkeypatch.setattr(
            plan_approval, "TaskSchedulerService",
            lambda db: SimpleNamespace(generate_on_approval=lambda plan_id: {"tasks_created": 0}),
        )

        doctor = _make_doctor_user()
        request = plan_approval.SimpleApprovalRequest(
            checklist=plan_approval.ApprovalChecklist(
                videos_verified=False,  # Missing
                progression_defined=True,
                red_flags_defined=True,
                contraindications_reviewed=True,
            ),
        )

        response = plan_approval.approve_plan_by_id(
            plan_id=1,
            request=request,
            db=db,
            current_user=doctor,
            clinic_id=1,
        )

        assert response["success"] is True
        assert any("videos are not fully verified" in w for w in response["warnings"])

    async def test_approve_without_contraindications_reviewed_rejected(self):
        """Approval fails when contraindications_reviewed is unchecked."""
        db = _FakeDB()
        plan = _make_plan(status="validated", is_approved=False)
        exercises = [_make_exercise()]

        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, exercises)
        db.set_result(DoctorPatient, [_make_assignment()])

        doctor = _make_doctor_user()
        request = plan_approval.SimpleApprovalRequest(
            checklist=plan_approval.ApprovalChecklist(
                videos_verified=True,
                progression_defined=True,
                red_flags_defined=True,
                contraindications_reviewed=False,  # Missing
            ),
        )

        with pytest.raises(HTTPException) as exc_info:
            plan_approval.approve_plan_by_id(
                plan_id=1,
                request=request,
                db=db,
                current_user=doctor,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 400

    async def test_approve_plan_not_found(self):
        """Approve non-existent plan returns 404."""
        db = _FakeDB()
        db.set_result(RehabPlan, [])

        doctor = _make_doctor_user()

        with pytest.raises(HTTPException) as exc_info:
            plan_approval.approve_plan_by_id(
                plan_id=999,
                request=None,
                db=db,
                current_user=doctor,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 404

    async def test_approve_plan_patient_role_rejected(self):
        """Patient role cannot approve plans."""
        db = _FakeDB()
        plan = _make_plan(status="draft")
        db.set_result(RehabPlan, [plan])

        patient_user = _make_patient_user()

        with pytest.raises(HTTPException) as exc_info:
            plan_approval.approve_plan_by_id(
                plan_id=1,
                request=None,
                db=db,
                current_user=patient_user,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 403

    async def test_approve_blocked_plan_returns_error(self, monkeypatch):
        """Cannot approve plan in terminal blocked state."""
        db = _FakeDB()
        plan = _make_plan(status="blocked", is_approved=False)
        exercises = [_make_exercise()]

        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, exercises)
        db.set_result(DoctorPatient, [_make_assignment()])
        db.set_result(Patient, [_make_patient()])
        db.set_result(BaselineAssessment, [])

        monkeypatch.setattr(
            plan_approval, "TaskSchedulerService",
            lambda db: SimpleNamespace(generate_on_approval=lambda plan_id: {"tasks_created": 0}),
        )

        doctor = _make_doctor_user()
        request = plan_approval.SimpleApprovalRequest(
            checklist=plan_approval.ApprovalChecklist(
                videos_verified=True,
                progression_defined=True,
                red_flags_defined=True,
                contraindications_reviewed=True,
                safety_warnings_reviewed=True,
            ),
        )

        with pytest.raises(HTTPException) as exc_info:
            plan_approval.approve_plan_by_id(
                plan_id=1,
                request=request,
                db=db,
                current_user=doctor,
                clinic_id=1,
            )

        assert exc_info.value.status_code in (400, 409)


    # ─────────────────────────────────────────────────────────────────────
    # Warn-Never-Block philosophy (C-6): plans are NEVER hard-blocked on
    # safety content; the doctor is warned (in red, surfaced by the UI) and
    # must ACKNOWLEDGE only for CRITICAL conditions. These tests lock that in.
    # ─────────────────────────────────────────────────────────────────────

    async def test_missing_red_flags_warns_but_approves(self, monkeypatch):
        """Warn-Never-Block: a plan missing red flags is NOT blocked — it
        approves with a warning (previously this hard-blocked with 400)."""
        db = _FakeDB()
        plan = _make_plan(status="validated", is_approved=False, red_flags=[])
        exercises = [_make_exercise()]
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, exercises)
        db.set_result(DoctorPatient, [_make_assignment()])
        db.set_result(Patient, [_make_patient()])
        db.set_result(BaselineAssessment, [])
        monkeypatch.setattr(
            plan_approval, "TaskSchedulerService",
            lambda db: SimpleNamespace(generate_on_approval=lambda plan_id: {"tasks_created": 0}),
        )
        doctor = _make_doctor_user()
        request = self._make_complete_checklist()

        response = plan_approval.approve_plan_by_id(
            plan_id=1, request=request, db=db, current_user=doctor, clinic_id=1,
        )
        assert response["success"] is True
        assert plan.status == "approved"

    async def test_critical_block_ddi_requires_acknowledgment(self):
        """A CRITICAL per-patient condition (a 'Block'-severity drug interaction
        in this plan) requires the doctor to acknowledge before approval. Without
        safety_warnings_reviewed, approval is held (not permanently blocked)."""
        db = _FakeDB()
        plan = _make_plan(
            status="validated", is_approved=False,
            ai_raw_response={
                "drug_interactions": [
                    {"title": "Warfarin + NSAID", "severity": "Block",
                     "description": "Bleeding risk for this patient."}
                ]
            },
        )
        exercises = [_make_exercise()]
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, exercises)
        db.set_result(DoctorPatient, [_make_assignment()])
        db.set_result(Patient, [_make_patient()])
        db.set_result(BaselineAssessment, [])
        doctor = _make_doctor_user()
        request = plan_approval.SimpleApprovalRequest(
            checklist=plan_approval.ApprovalChecklist(
                videos_verified=True, progression_defined=True,
                red_flags_defined=True, contraindications_reviewed=True,
                safety_warnings_reviewed=False,
            ),
        )
        with pytest.raises(HTTPException) as exc_info:
            plan_approval.approve_plan_by_id(
                plan_id=1, request=request, db=db, current_user=doctor, clinic_id=1,
            )
        assert exc_info.value.status_code == 400

    async def test_critical_block_ddi_approves_once_acknowledged(self, monkeypatch):
        """The SAME critical plan approves once the doctor acknowledges
        (safety_warnings_reviewed=True) — acknowledgment unblocks, never a
        permanent block. This is the heart of Warn-Never-Block."""
        db = _FakeDB()
        plan = _make_plan(
            status="validated", is_approved=False,
            ai_raw_response={
                "drug_interactions": [
                    {"title": "Warfarin + NSAID", "severity": "Block",
                     "description": "Bleeding risk for this patient."}
                ]
            },
        )
        exercises = [_make_exercise()]
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, exercises)
        db.set_result(DoctorPatient, [_make_assignment()])
        db.set_result(Patient, [_make_patient()])
        db.set_result(BaselineAssessment, [])
        monkeypatch.setattr(
            plan_approval, "TaskSchedulerService",
            lambda db: SimpleNamespace(generate_on_approval=lambda plan_id: {"tasks_created": 0}),
        )
        doctor = _make_doctor_user()
        request = self._make_complete_checklist()

        response = plan_approval.approve_plan_by_id(
            plan_id=1, request=request, db=db, current_user=doctor, clinic_id=1,
        )
        assert response["success"] is True
        assert plan.status == "approved"

    async def test_absent_emergency_content_needs_no_acknowledgment(self, monkeypatch):
        """Plan-level emergency content (red flags, stop criteria) was retired on
        2026-10-01: a plan without it approves with no [CRITICAL] acknowledgement,
        where it used to be held until safety_warnings_reviewed (ledger L-39)."""
        db = _FakeDB()
        plan = _make_plan(status="validated", is_approved=False, red_flags=[], stop_criteria=[])
        exercises = [_make_exercise()]
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, exercises)
        db.set_result(DoctorPatient, [_make_assignment()])
        db.set_result(Patient, [_make_patient()])
        db.set_result(BaselineAssessment, [])
        monkeypatch.setattr(
            plan_approval, "TaskSchedulerService",
            lambda db: SimpleNamespace(generate_on_approval=lambda plan_id: {"tasks_created": 0}),
        )
        doctor = _make_doctor_user()
        request = plan_approval.SimpleApprovalRequest(
            checklist=plan_approval.ApprovalChecklist(
                videos_verified=True, progression_defined=True,
                contraindications_reviewed=True, safety_warnings_reviewed=False,
            ),
        )
        response = plan_approval.approve_plan_by_id(
            plan_id=1, request=request, db=db, current_user=doctor, clinic_id=1,
        )
        assert response["success"] is True
        assert plan.status == "approved"


class TestPlanReject:
    """Tests for POST /api/plan-approval/{plan_id}/reject endpoint."""

    async def test_reject_draft_plan(self):
        """Reject a draft plan with reason succeeds."""
        db = _FakeDB()
        plan = _make_plan(status="draft", is_approved=False)

        db.set_result(RehabPlan, [plan])
        db.set_result(DoctorPatient, [_make_assignment()])

        doctor = _make_doctor_user()
        request = plan_approval.RejectRequest(
            reason="Exercises not appropriate for patient condition",
            clinical_notes="Need lower intensity program",
        )

        response = plan_approval.reject_plan(
            plan_id=1,
            request=request,
            db=db,
            current_user=doctor,
            clinic_id=1,
        )

        assert response["success"] is True
        assert response["plan_id"] == 1
        assert plan.status == "rejected"
        assert db.committed is True

    async def test_reject_approved_plan_fails(self):
        """Cannot reject an already approved plan."""
        db = _FakeDB()
        plan = _make_plan(status="approved", is_approved=True)

        db.set_result(RehabPlan, [plan])
        db.set_result(DoctorPatient, [_make_assignment()])

        doctor = _make_doctor_user()
        request = plan_approval.RejectRequest(reason="Test rejection")

        with pytest.raises(HTTPException) as exc_info:
            plan_approval.reject_plan(
                plan_id=1,
                request=request,
                db=db,
                current_user=doctor,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 400

    async def test_reject_plan_not_found(self):
        """Reject non-existent plan returns 404."""
        db = _FakeDB()
        db.set_result(RehabPlan, [])

        doctor = _make_doctor_user()
        request = plan_approval.RejectRequest(reason="Test")

        with pytest.raises(HTTPException) as exc_info:
            plan_approval.reject_plan(
                plan_id=999,
                request=request,
                db=db,
                current_user=doctor,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 404

    async def test_reject_plan_patient_role_rejected(self):
        """Patient role cannot reject plans."""
        db = _FakeDB()
        plan = _make_plan(status="draft")
        db.set_result(RehabPlan, [plan])

        patient_user = _make_patient_user()
        request = plan_approval.RejectRequest(reason="Test")

        with pytest.raises(HTTPException) as exc_info:
            plan_approval.reject_plan(
                plan_id=1,
                request=request,
                db=db,
                current_user=patient_user,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 403

    async def test_reject_terminal_plan_returns_conflict(self):
        """Cannot reject plan in terminal state (blocked/expired/completed)."""
        db = _FakeDB()
        plan = _make_plan(status="completed", is_approved=False)

        db.set_result(RehabPlan, [plan])
        db.set_result(DoctorPatient, [_make_assignment()])

        doctor = _make_doctor_user()
        request = plan_approval.RejectRequest(reason="Test rejection")

        with pytest.raises(HTTPException) as exc_info:
            plan_approval.reject_plan(
                plan_id=1,
                request=request,
                db=db,
                current_user=doctor,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 409


# ============================================================================
# C. PLAN DELIVERY FLOW
# ============================================================================

class TestPlanDelivery:
    """Tests for plan delivery confirmation endpoints."""

    def test_mark_plan_opened(self):
        """Patient opens delivered plan sets opened_at."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(status="delivered", is_approved=True)
        conf = _make_delivery_confirmation(plan_id=1, patient_id=1, opened_at=None)

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanDeliveryConfirmation, [conf])

        user = _make_patient_user()

        response = plan_delivery.mark_plan_opened(
            plan_id=1,
            db=db,
            current_user=user,
        )

        assert response["status"] == "opened"
        assert response["plan_id"] == 1
        assert db.committed is True

    def test_mark_plan_opened_no_patient(self):
        """Mark opened fails when no patient record found."""
        db = _FakeDB()
        db.set_result(Patient, [])

        user = _make_patient_user()

        with pytest.raises(HTTPException) as exc_info:
            plan_delivery.mark_plan_opened(
                plan_id=1,
                db=db,
                current_user=user,
            )

        assert exc_info.value.status_code == 404

    def test_mark_plan_opened_plan_not_found(self):
        """Mark opened fails when plan not found for patient."""
        db = _FakeDB()
        patient = _make_patient()

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [])  # No plan

        user = _make_patient_user()

        with pytest.raises(HTTPException) as exc_info:
            plan_delivery.mark_plan_opened(
                plan_id=999,
                db=db,
                current_user=user,
            )

        assert exc_info.value.status_code == 404

    def test_acknowledge_plan(self):
        """Patient acknowledges plan sets acknowledged_at."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(status="delivered", is_approved=True)
        conf = _make_delivery_confirmation(plan_id=1, patient_id=1)

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanDeliveryConfirmation, [conf])

        user = _make_patient_user()
        body = plan_delivery.AcknowledgeRequest(read_duration_seconds=120)

        response = plan_delivery.acknowledge_plan(
            plan_id=1,
            body=body,
            db=db,
            current_user=user,
        )

        assert response["status"] == "acknowledged"
        assert response["plan_id"] == 1
        assert db.committed is True

    def test_get_delivery_status(self):
        """Get delivery status returns all confirmation timestamps."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(status="delivered", is_approved=True)
        now = datetime.now(timezone.utc)
        conf = _make_delivery_confirmation(
            plan_id=1,
            patient_id=1,
            opened_at=now,
            acknowledged_at=now,
            read_time_seconds=90,
        )

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanDeliveryConfirmation, [conf])

        user = _make_patient_user()

        response = plan_delivery.get_plan_delivery(
            plan_id=1,
            db=db,
            current_user=user,
        )

        assert response["plan_id"] == 1
        assert response["opened_at"] is not None
        assert response["acknowledged_at"] is not None
        assert response["read_time_seconds"] == 90


# ============================================================================
# D. PLAN EXERCISES FLOW
# ============================================================================

class TestPlanExercisesList:
    """Tests for GET /api/plan-exercises/plan/{plan_id}/exercises endpoint."""

    async def test_list_plan_exercises(self):
        """List exercises returns active exercises for a plan."""
        db = _FakeDB()
        plan = _make_plan(status="draft")
        exercises = [
            _make_exercise(id=1, exercise_name="Quad Set", sort_order=0),
            _make_exercise(id=2, exercise_name="Heel Slides", sort_order=1),
        ]

        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, exercises)
        db.set_result(DoctorPatient, [_make_assignment()])

        doctor = _make_doctor_user()

        response = plan_exercises.list_plan_exercises(
            plan_id=1,
            include_inactive=False,
            current_user=doctor,
            db=db,
            clinic_id=1,
        )

        assert len(response) == 2

    async def test_list_exercises_patient_role_rejected(self):
        """Patient role cannot list plan exercises through doctor endpoint."""
        db = _FakeDB()
        plan = _make_plan(status="draft")
        db.set_result(RehabPlan, [plan])

        patient_user = _make_patient_user()

        with pytest.raises(HTTPException) as exc_info:
            plan_exercises.list_plan_exercises(
                plan_id=1,
                include_inactive=False,
                current_user=patient_user,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 403


class TestPlanExerciseAdd:
    """Tests for POST /api/plan-exercises/plan/{plan_id}/exercises endpoint."""

    async def test_add_exercise_to_draft_plan(self):
        """Add exercise to a draft plan succeeds."""
        db = _FakeDB()
        plan = _make_plan(status="draft", is_approved=False, ai_provider=None, ai_raw_response=None)

        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, [])
        db.set_result(DoctorPatient, [_make_assignment()])

        doctor = _make_doctor_user()
        request = plan_exercises.ExerciseCreate(
            exercise_name="Wall Squats",
            target_area="quadriceps",
            sets=3,
            reps=10,
            frequency="daily",
        )

        plan_exercises.add_exercise_to_plan(
            plan_id=1,
            request=request,
            current_user=doctor,
            db=db,
            clinic_id=1,
        )

        assert len(db.added) >= 1
        assert db.committed is True

    async def test_add_exercise_to_approved_plan_requires_new_reviewed_version(self):
        db = _FakeDB()
        db.set_result(RehabPlan, [_make_plan(status="approved", is_approved=True)])
        db.set_result(DoctorPatient, [_make_assignment()])
        with pytest.raises(HTTPException) as exc_info:
            plan_exercises.add_exercise_to_plan(
                plan_id=1, request=plan_exercises.ExerciseCreate(
                    exercise_name="Fixture exercise", sets=2, reps=8, frequency="daily"),
                current_user=_make_doctor_user(), db=db, clinic_id=1)
        assert exc_info.value.status_code == 409
        assert not db.added and not db.committed

    async def test_add_exercise_to_terminal_plan_rejected(self):
        """Cannot add an exercise to a TERMINAL plan (completed/rejected/etc.)."""
        db = _FakeDB()
        plan = _make_plan(status="completed", is_approved=True)

        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, [])
        db.set_result(DoctorPatient, [_make_assignment()])

        doctor = _make_doctor_user()
        request = plan_exercises.ExerciseCreate(
            exercise_name="Wall Squats",
            sets=3,
            reps=10,
            frequency="daily",
        )

        with pytest.raises(HTTPException) as exc_info:
            plan_exercises.add_exercise_to_plan(
                plan_id=1,
                request=request,
                current_user=doctor,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 409


class TestPlanExerciseDelete:
    """Tests for DELETE /api/plan-exercises/exercise/{exercise_id} endpoint."""

    async def test_soft_delete_exercise(self):
        """Soft delete sets is_active=False."""
        db = _FakeDB()
        exercise = _make_exercise(id=1)
        plan = _make_plan(status="draft", ai_provider=None, ai_raw_response=None)

        db.set_result(PlanExercise, [exercise])
        db.set_result(RehabPlan, [plan])
        db.set_result(DoctorPatient, [_make_assignment()])

        doctor = _make_doctor_user()

        response = plan_exercises.delete_exercise(
            exercise_id=1,
            hard_delete=False,
            current_user=doctor,
            db=db,
            clinic_id=1,
        )

        assert response["status"] == "deleted"
        assert response["hard_delete"] is False
        assert db.committed is True

    async def test_delete_nonexistent_exercise(self):
        """Delete nonexistent exercise returns 404."""
        db = _FakeDB()
        db.set_result(PlanExercise, [])

        doctor = _make_doctor_user()

        with pytest.raises(HTTPException) as exc_info:
            plan_exercises.delete_exercise(
                exercise_id=999,
                hard_delete=False,
                current_user=doctor,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 404


# ============================================================================
# E. PATIENT PLAN VIEWS
# ============================================================================

class TestPatientMyPlans:
    """Tests for GET /api/plans/my endpoint."""

    async def test_get_my_plans_returns_approved_only(self):
        """Patient sees only approved/active/delivered/completed plans."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(status="approved", is_approved=True)

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_token_data()

        response = plans.get_my_rehab_plans(
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert len(response) == 1
        assert response[0]["status"] == "approved"

    async def test_get_my_plans_patient_not_found(self):
        """Patient not found returns 404."""
        db = _FakeDB()
        db.set_result(Patient, [])

        token_data = _make_token_data()

        with pytest.raises(HTTPException) as exc_info:
            plans.get_my_rehab_plans(
                token_data=token_data,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 404


class TestPatientActivePlan:
    """Tests for GET /api/plans/my/active endpoint."""

    async def test_active_plan_returns_plan(self):
        """Active plan endpoint returns plan details when active plan exists."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(status="active", is_approved=True)
        exercises = [_make_exercise()]

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, exercises)

        token_data = _make_token_data()

        response = plans.get_active_plan(
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert response["status"] == "active"
        assert response["plan"] is not None
        assert response["plan"]["plan_id"] == 1

    async def test_active_plan_no_plan(self):
        """When no active plan exists, returns no_active_plan status."""
        db = _FakeDB()
        patient = _make_patient()

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [])

        token_data = _make_token_data()

        response = plans.get_active_plan(
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert response["status"] == "no_active_plan"
        assert response["plan"] is None


class TestDoctorPatientPlans:
    """Tests for GET /api/plans/patient/{patient_id} endpoint."""

    async def test_doctor_can_view_assigned_patient_plans(self):
        """Doctor can view plans for their assigned patients."""
        db = _FakeDB()
        assignment = _make_assignment()
        plan = _make_plan(status="approved", is_approved=True)

        db.set_result(DoctorPatient, [assignment])
        db.set_result(RehabPlan, [plan])

        doctor = _make_doctor_user()

        response = plans.get_patient_plans_for_doctor(
            patient_id=1,
            current_user=doctor,
            db=db,
            clinic_id=1,
        )

        assert len(response) == 1
        assert response[0]["plan_id"] == 1

    async def test_doctor_cannot_view_unassigned_patient(self):
        """Doctor cannot view plans for patients not assigned to them."""
        db = _FakeDB()
        db.set_result(DoctorPatient, [])  # No assignment

        doctor = _make_doctor_user()

        with pytest.raises(HTTPException) as exc_info:
            plans.get_patient_plans_for_doctor(
                patient_id=1,
                current_user=doctor,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 403


# ============================================================================
# F. PLAN STATUS TRANSITIONS
# ============================================================================

class TestPlanStatusTransitions:
    """Tests for RehabPlan.transition_to() state machine."""

    def test_draft_to_validated(self):
        """Draft plan can transition to validated."""
        plan = RehabPlan()
        plan.status = "draft"

        result = plan.transition_to("validated")

        assert result is True
        assert plan.status == "validated"

    def test_draft_to_blocked(self):
        """Draft plan can transition to blocked."""
        plan = RehabPlan()
        plan.status = "draft"

        result = plan.transition_to("blocked")

        assert result is True
        assert plan.status == "blocked"

    def test_draft_to_rejected(self):
        """Draft plan can transition to rejected."""
        plan = RehabPlan()
        plan.status = "draft"

        result = plan.transition_to("rejected")

        assert result is True
        assert plan.status == "rejected"
        assert plan.is_approved is False

    def test_validated_to_approved(self):
        """Validated plan can transition to approved."""
        plan = RehabPlan()
        plan.status = "validated"

        result = plan.transition_to("approved", actor_id=200)

        assert result is True
        assert plan.status == "approved"
        assert plan.is_approved is True
        assert plan.approved_at is not None

    def test_validated_to_rejected(self):
        """Validated plan can transition to rejected."""
        plan = RehabPlan()
        plan.status = "validated"

        result = plan.transition_to("rejected")

        assert result is True
        assert plan.status == "rejected"
        assert plan.is_approved is False

    def test_approved_to_delivered(self):
        """Approved plan can transition to delivered."""
        plan = RehabPlan()
        plan.status = "approved"

        result = plan.transition_to("delivered")

        assert result is True
        assert plan.status == "delivered"
        assert plan.delivered_at is not None

    def test_delivered_to_active(self):
        """Delivered plan can transition to active."""
        plan = RehabPlan()
        plan.status = "delivered"

        result = plan.transition_to("active")

        assert result is True
        assert plan.status == "active"
        assert plan.activated_at is not None

    def test_active_to_paused(self):
        """Active plan can transition to paused."""
        plan = RehabPlan()
        plan.status = "active"
        plan.pause_count = 0

        result = plan.transition_to("paused")

        assert result is True
        assert plan.status == "paused"
        assert plan.is_paused is True
        assert plan.pause_count == 1

    def test_paused_to_active(self):
        """Paused plan can transition back to active."""
        plan = RehabPlan()
        plan.status = "paused"

        result = plan.transition_to("active")

        assert result is True
        assert plan.status == "active"
        assert plan.is_paused is False

    def test_active_to_completed(self):
        """Active plan can transition to completed."""
        plan = RehabPlan()
        plan.status = "active"

        result = plan.transition_to("completed")

        assert result is True
        assert plan.status == "completed"
        assert plan.completed_at is not None

    def test_blocked_is_terminal(self):
        """Blocked plan cannot transition to any state."""
        plan = RehabPlan()
        plan.status = "blocked"

        result = plan.transition_to("draft")

        assert result is False
        assert plan.status == "blocked"

    def test_expired_is_terminal(self):
        """Expired plan cannot transition to any state."""
        plan = RehabPlan()
        plan.status = "expired"

        result = plan.transition_to("active")

        assert result is False
        assert plan.status == "expired"

    def test_invalid_transition_draft_to_active(self):
        """Draft plan cannot skip directly to active."""
        plan = RehabPlan()
        plan.status = "draft"

        result = plan.transition_to("active")

        assert result is False
        assert plan.status == "draft"

    def test_invalid_transition_draft_to_delivered(self):
        """Draft plan cannot skip directly to delivered."""
        plan = RehabPlan()
        plan.status = "draft"

        result = plan.transition_to("delivered")

        assert result is False
        assert plan.status == "draft"

    def test_rejected_can_go_back_to_draft(self):
        """Rejected plan can be re-drafted."""
        plan = RehabPlan()
        plan.status = "rejected"

        result = plan.transition_to("draft")

        assert result is True
        assert plan.status == "draft"

    def test_delivered_to_awaiting_start_rejected(self):
        """delivered → awaiting_start is rejected; legacy status removed in Sprint 3."""
        plan = RehabPlan()
        plan.status = "delivered"

        result = plan.transition_to("awaiting_start")

        assert result is False
        assert plan.status == "delivered"

    def test_awaiting_start_is_coerced_to_delivered(self):
        """Setting status to legacy 'awaiting_start' is coerced to 'delivered' by the validator."""
        plan = RehabPlan()
        plan.status = "awaiting_start"

        assert plan.status == "delivered"

    def test_delayed_is_coerced_to_active(self):
        """Setting status to legacy 'delayed' is coerced to 'active' by the validator."""
        plan = RehabPlan()
        plan.status = "active"
        plan.transition_to("paused")
        plan.status = "delayed"

        assert plan.status == "active"

    def test_full_lifecycle_draft_to_completed(self):
        """Test the full lifecycle: draft -> validated -> approved -> delivered -> active -> completed."""
        plan = RehabPlan()
        plan.status = "draft"
        plan.pause_count = 0

        assert plan.transition_to("validated") is True
        assert plan.transition_to("approved", actor_id=200) is True
        assert plan.is_approved is True
        assert plan.transition_to("delivered") is True
        assert plan.transition_to("active") is True
        assert plan.transition_to("completed") is True
        assert plan.status == "completed"


# ============================================================================
# G. PLAN TEMPLATES (static endpoint)
# ============================================================================

# TestPlanTemplates removed with GET /api/plans/templates (S9: hardcoded disease templates).
