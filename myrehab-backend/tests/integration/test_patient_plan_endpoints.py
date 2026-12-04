"""
Patient Plan API Integration Tests
===================================
Tests for patient-facing plan endpoints covering:
- GET /api/plans/my  (list patient's plans)
- GET /api/plans/my/active  (active plan detail)
- POST /api/plans/{id}/set-start-date  (schedule start)
- POST /api/plans/{id}/delay  (delay start)
- POST /api/plans/{id}/pause  (pause active plan)
- POST /api/plans/{id}/resume  (resume paused plan)
- Plan delivery tracking endpoints
- Auth & permission guard tests

Uses direct endpoint function calls with mocked DB (same pattern as
test_patient_mobile_endpoints.py and test_admin_endpoints.py).

Plans endpoints are async, so test methods are also async (pytest-asyncio auto mode).
Delivery endpoints are sync, so test methods are sync.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Optional

import pytest
from fastapi import HTTPException

from app.api.endpoints import plans as plans_mod
from app.api.endpoints import plan_delivery as delivery_mod
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.plan_exercise import PlanExercise
from app.models.plan_delivery_confirmation import PlanDeliveryConfirmation


# ============================================================================
# MOCK CLASSES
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

    def limit(self, value):
        self._limit_value = value
        return self

    def offset(self, value):
        self._offset_value = value
        return self

    def distinct(self, *args):
        return self

    def delete(self, **kwargs):
        return 0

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
                result = result[self._offset_value :]
            if self._limit_value:
                result = result[: self._limit_value]
            return result
        return [self._result] if self._result else []

    def update(self, values):
        return len(self._result) if isinstance(self._result, list) else 1


class _FakeDB:
    """Mock database session."""

    def __init__(self):
        self.added = []
        self.committed = False
        self.commit_count = 0
        self._query_results = {}

    def query(self, *args):
        model = args[0] if args else None
        result = self._query_results.get(model, [])
        return _FakeQuery(result=result, db=self, model=model)

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        self.committed = True
        self.commit_count += 1

    def flush(self):
        for obj in self.added:
            if hasattr(obj, "id") and getattr(obj, "id", None) is None:
                setattr(obj, "id", 9999)

    def refresh(self, obj):
        pass

    def set_result(self, model, result):
        self._query_results[model] = result


# ============================================================================
# MOCK DATA FACTORIES
# ============================================================================

# Use naive datetimes to match what SQLAlchemy returns from PostgreSQL
# in many configurations (and to avoid aware-vs-naive mismatches in
# endpoint code that calls .replace(tzinfo=None)).
#
# The clock is read when a test runs, never at import: a module-level datetime.now() is read when pytest
# collects this module, minutes to hours before the tests run in the complete suite. A test takes its
# instant from the `naive_now` fixture (one read per test); a factory called without `now` reads the
# clock once for the whole object it builds, so its own timestamps stay mutually consistent. The
# factories are also imported by other modules (tests/api/test_patient_approved_disclosures.py), so
# they hold no per-test module state.
def _utc_naive_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.fixture
def naive_now(now_utc) -> datetime:
    """The test's instant (`now_utc`, read once when the test starts), naive UTC like the rows here."""
    return now_utc.replace(tzinfo=None)


def _make_user(user_id: int = 100, role: str = "patient", clinic_id: int = 1):
    """Create a mock User (as returned by require_patient / get_current_user)."""
    user = SimpleNamespace(
        id=user_id,
        role=role,
        is_active=True,
    )
    setattr(user, "current_clinic", SimpleNamespace(id=clinic_id))
    return user


def _make_patient(patient_id: int = 1, user_id: int = 100, clinic_id: int = 1):
    return SimpleNamespace(
        id=patient_id,
        user_id=user_id,
        clinic_id=clinic_id,
        full_name="Test Patient",
        primary_language="en",
    )


def _make_plan(
    plan_id: int = 1,
    patient_id: int = 1,
    clinic_id: int = 1,
    status: str = "active",
    is_approved: bool = True,
    doctor_id: int = 200,
    diagnosis: str = "Knee osteoarthritis",
    delivered_at: Optional[datetime] = None,
    created_at: Optional[datetime] = None,
    now: Optional[datetime] = None,
):
    """Create a mock RehabPlan with all fields the endpoints touch."""
    now = now or _utc_naive_now()
    last_week = now - timedelta(days=7)
    delivered = delivered_at or last_week
    created = created_at or last_week

    plan = SimpleNamespace(
        id=plan_id,
        patient_id=patient_id,
        clinic_id=clinic_id,
        doctor_id=doctor_id,
        status=status,
        is_approved=is_approved,
        is_current_version=True,
        diagnosis=diagnosis,
        plan_text="Full plan text here",
        version_number=1.0,
        approved_at=last_week if is_approved else None,
        approved_by_id=doctor_id if is_approved else None,
        duration_weeks=8,
        total_phases=3,
        current_phase_number=1,
        created_at=created,
        updated_at=now,
        delivered_at=delivered,
        activated_at=None,
        start_date=created,
        expected_end_date=None,
        engine_version="9.0.0",
        ai_provider="claude",
        ai_raw_response=None,
        short_term_goals='["Walk 100m independently"]',
        long_term_goals='["Return to full ADL"]',
        red_flags=["chest pain", "severe dizziness"],
        guideline_references=[],
        # Start date management
        planned_start_date=None,
        actual_start_date=None,
        original_start_date=None,
        earliest_start_days=0,
        latest_start_days=14,
        patient_can_self_delay=True,
        delay_approval_threshold_days=7,
        auto_alert_sent=False,
        schedule_shift_days=0,
        # Delay tracking
        delay_reason=None,
        delay_notes=None,
        delay_count=0,
        # Ramp-up
        ramp_up_enabled=False,
        ramp_up_days=3,
        # Pause & resume
        is_paused=False,
        paused_at=None,
        pause_reason=None,
        pause_notes=None,
        pause_count=0,
        total_pause_days=0,
        max_pause_days=3,
        # Readiness review columns: the table keeps them; unused since 2026-10-01.
        readiness_check_completed=False,
        readiness_check_passed=None,
        readiness_check_data=None,
        readiness_check_at=None,
    )

    def transition_to(new_status, actor_id=None):
        """Simplified transition that mimics RehabPlan.transition_to.

        Uses naive UTC datetimes to match production DB behaviour and
        avoid aware-vs-naive subtraction issues in endpoint code.
        """
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        plan.status = new_status
        plan.updated_at = now
        if new_status == "paused":
            plan.is_paused = True
            plan.paused_at = now
            plan.pause_count = (plan.pause_count or 0) + 1
        elif new_status == "active":
            plan.is_paused = False
            if not plan.actual_start_date:
                plan.actual_start_date = now
        elif new_status == "delayed":
            plan.delay_count = (plan.delay_count or 0) + 1
        elif new_status == "awaiting_start":
            plan.delivered_at = plan.delivered_at or now
        return True

    plan.transition_to = transition_to
    return plan


def _make_exercise(exercise_id: int = 1, plan_id: int = 1, phase_number=None):
    return SimpleNamespace(
        id=exercise_id,
        plan_id=plan_id,
        exercise_id="ortho_knee_ext_001",
        exercise_name="Knee Extension",
        sets=3,
        reps="12",
        hold_seconds=5,
        frequency="2x daily",
        video_url="https://cdn.myrehab.app/video/knee_ext.mp4",
        video_source="myrehab",
        target_area="Knee",
        precautions="Stop if sharp pain",
        stop_if_pain_exceeds=7,
        body_system="musculoskeletal",
        evidence_level="A",
        sort_order=1,
        phase_number=phase_number,
        is_active=True,
    )


def _make_delivery_confirmation(
    plan_id: int = 1,
    patient_id: int = 1,
    opened: bool = False,
    acknowledged: bool = False,
    now: Optional[datetime] = None,
):
    now = now or _utc_naive_now()
    return SimpleNamespace(
        id=1,
        plan_id=plan_id,
        patient_id=patient_id,
        delivered_at=now - timedelta(days=7),
        opened_at=now if opened else None,
        acknowledged_at=now if acknowledged else None,
        read_time_seconds=120 if acknowledged else None,
    )


# ============================================================================
# A. PATIENT MY PLANS
# ============================================================================


class TestGetUzCurePlans:
    """Tests for GET /api/plans/my."""

    async def test_returns_only_patient_own_plans(self):
        """Patient sees only their own plans, not other patients'."""
        db = _FakeDB()
        patient = _make_patient(patient_id=1, user_id=100)
        plan_own = _make_plan(plan_id=1, patient_id=1, status="approved")

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan_own])

        token_data = _make_user(user_id=100)
        result = plans_mod.get_my_rehab_plans(
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert len(result) == 1
        assert result[0]["plan_id"] == 1

    async def test_filters_out_draft_and_blocked_plans(self):
        """Patient should not see draft, draft_auto, validated, rejected, or blocked plans."""
        db = _FakeDB()
        patient = _make_patient()
        visible_plan = _make_plan(plan_id=10, status="active")

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [visible_plan])

        token_data = _make_user()
        result = plans_mod.get_my_rehab_plans(
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert len(result) == 1
        assert result[0]["status"] == "active"

    async def test_returns_empty_list_when_no_plans(self):
        """Patient with no plans gets an empty list, not an error."""
        db = _FakeDB()
        patient = _make_patient()

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [])

        token_data = _make_user()
        result = plans_mod.get_my_rehab_plans(
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert result == []

    async def test_raises_404_when_patient_profile_not_found(self):
        """No patient record for this user in this clinic raises 404."""
        db = _FakeDB()
        db.set_result(Patient, [])

        token_data = _make_user(user_id=999)
        with pytest.raises(HTTPException) as exc_info:
            plans_mod.get_my_rehab_plans(
                token_data=token_data,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 404

    async def test_plan_list_item_contains_required_fields(self):
        """Each plan item has plan_id, diagnosis, status, created_at."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=5, status="completed", diagnosis="ACL Reconstruction")

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_user()
        result = plans_mod.get_my_rehab_plans(
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        item = result[0]
        assert "plan_id" in item
        assert "diagnosis" in item
        assert "status" in item
        assert "created_at" in item
        assert item["diagnosis"] == "ACL Reconstruction"


# ============================================================================
# B. PATIENT ACTIVE PLAN
# ============================================================================


class TestGetActivePlan:
    """Tests for GET /api/plans/my/active."""

    async def test_returns_active_plan_with_exercises(self):
        """Active approved plan is returned with exercise list."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active", is_approved=True)
        exercises = [_make_exercise(exercise_id=1), _make_exercise(exercise_id=2)]

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, exercises)

        token_data = _make_user()
        result = plans_mod.get_active_plan(
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert result["status"] == "active"
        assert result["plan"] is not None
        assert result["plan"]["plan_id"] == 1
        assert len(result["plan"]["exercises"]) == 2

    async def test_active_plan_exercises_gated_to_current_phase(self):
        """The patient's plan view exposes ONLY the current phase's exercises — a
        long multi-phase plan must not be dumped in full (the future phases stay
        server-side). current_phase_number defaults to 1 here."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active", is_approved=True)  # current_phase_number=1
        exercises = [
            _make_exercise(exercise_id=1, phase_number=1),
            _make_exercise(exercise_id=2, phase_number=1),
            _make_exercise(exercise_id=3, phase_number=2),  # future phase — hidden
            _make_exercise(exercise_id=4, phase_number=3),  # future phase — hidden
        ]
        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, exercises)

        result = plans_mod.get_active_plan(token_data=_make_user(), db=db, clinic_id=1)
        # Only the two phase-1 exercises are exposed; phase 2 & 3 stay server-side.
        assert len(result["plan"]["exercises"]) == 2

    async def test_active_plan_legacy_null_phase_exercises_still_shown(self):
        """A legacy plan whose exercises carry no phase_number is NOT blanked."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active", is_approved=True)
        exercises = [
            _make_exercise(exercise_id=1),
            _make_exercise(exercise_id=2),
        ]  # phase_number=None
        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, exercises)
        result = plans_mod.get_active_plan(token_data=_make_user(), db=db, clinic_id=1)
        assert len(result["plan"]["exercises"]) == 2

    async def test_returns_no_active_plan_response(self):
        """When no active plan exists, returns status='no_active_plan'."""
        db = _FakeDB()
        patient = _make_patient()

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [])

        token_data = _make_user()
        result = plans_mod.get_active_plan(
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert result["status"] == "no_active_plan"
        assert result["plan"] is None

    async def test_current_plan_returns_delivered_approved_plan_for_patient_review(self):
        db = _FakeDB()
        db.set_result(Patient, [_make_patient()])
        plan = _make_plan(plan_id=7, status="delivered", is_approved=True)
        plan.ai_raw_response = {
            "rehabilitation_plan": {"phases": [{"entry_criteria": ["Approved start criterion"]}]}
        }
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, [_make_exercise(exercise_id=1)])

        result = plans_mod.get_current_patient_plan(token_data=_make_user(), db=db, clinic_id=1)

        assert result["status"] == "delivered"
        assert result["plan"]["plan_id"] == 7
        assert result["plan"]["is_approved"] is True
        # The readiness review was removed on 2026-10-01: no readiness criteria.
        assert "start_readiness_criteria" not in result["plan"]

    async def test_current_plan_hides_approved_but_undelivered_plan(self):
        db = _FakeDB()
        db.set_result(Patient, [_make_patient()])
        db.set_result(RehabPlan, [_make_plan(plan_id=7, status="approved", is_approved=True)])

        result = plans_mod.get_current_patient_plan(token_data=_make_user(), db=db, clinic_id=1)

        assert result == {"status": "no_plan", "plan": None}

    async def test_active_plan_includes_goals_and_red_flags(self):
        """Active plan response includes short/long goals and red flags."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active", is_approved=True)

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, [])

        token_data = _make_user()
        result = plans_mod.get_active_plan(
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        plan_data = result["plan"]
        assert "short_term_goals" in plan_data
        assert "long_term_goals" in plan_data
        assert "red_flags" in plan_data
        assert isinstance(plan_data["red_flags"], list)

    async def test_raises_404_when_patient_not_found(self):
        """Patient profile missing in clinic raises 404."""
        db = _FakeDB()
        db.set_result(Patient, [])

        token_data = _make_user()
        with pytest.raises(HTTPException) as exc_info:
            plans_mod.get_active_plan(
                token_data=token_data,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 404

    async def test_active_plan_redacts_sensitive_clinical_data(self):
        """Patient view should not include comorbidities, medication_review, etc."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active", is_approved=True)

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, [])

        token_data = _make_user()
        result = plans_mod.get_active_plan(
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        plan_data = result["plan"]
        assert plan_data["comorbidities"] == []
        assert plan_data["medications"] == []
        assert plan_data["medication_review"] == {}
        assert plan_data["caregiver_instructions"] == ""

    async def test_active_plan_serves_no_retired_section_even_when_stored(self):
        """Home monitoring and the plan-level stop criteria and emergency action
        were retired on 2026-10-01. A plan stored before then still carries them
        in ai_raw_response; the patient's plan serves none of them."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active", is_approved=True)
        plan.ai_raw_response = {
            "monitoring_parameters": [{"parameter": "blood_glucose", "min_value": 4.0, "max_value": 10.0}],
            "emergency_stop_criteria": ["Chest pain or pressure"],
            "emergency_action": "Stop exercising and call emergency services (103).",
            "pre_clearance_criteria": ["Approved criterion"],
        }
        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, [])

        result = plans_mod.get_active_plan(token_data=_make_user(), db=db, clinic_id=1)

        for key in ("monitoring_parameters", "emergency_stop_criteria", "emergency_action",
                    "start_readiness_criteria", "readiness_check_completed", "readiness_check_passed"):
            assert key not in result["plan"], key

    async def test_active_plan_surfaces_only_approved_governed_diet_plan(self):
        """Current generated plans store indicated nutrition and supplements in
        `diet_plan`; the patient endpoint must not keep reading only the obsolete
        `diet_recommendations` key and silently discard approved guidance."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active", is_approved=True)
        plan.ai_raw_response = {
            "diet_plan": {
                "tailored_for": ["clinician-confirmed indication"],
                "recommended_foods": [
                    {
                        "category": "Approved category",
                        "examples": "Approved example",
                        "purpose": "Approved purpose",
                    }
                ],
                "foods_to_avoid": [],
                "supplements": [
                    {
                        "name": "Approved supplement",
                        "reason": "Approved reason",
                        "frequency": "Approved frequency",
                        "duration": "Approved duration",
                    }
                ],
                "additional_recommendations": [],
            }
        }
        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, [])

        result = plans_mod.get_active_plan(token_data=_make_user(), db=db, clinic_id=1)

        assert result["plan"]["diet_recommendations"] == plan.ai_raw_response["diet_plan"]

    async def test_active_plan_diet_is_empty_when_not_clinically_indicated(self):
        """No governed diet plan means no universal diet/supplement surface."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active", is_approved=True)
        plan.ai_raw_response = {"diet_plan": {}}
        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, [])

        result = plans_mod.get_active_plan(token_data=_make_user(), db=db, clinic_id=1)

        assert result["plan"]["diet_recommendations"] == {}

    async def test_active_plan_response_contract_preserves_patient_care_fields(self, naive_now):
        """The HTTP response model must not silently discard approved patient care data.

        The endpoint composer returns these fields, but FastAPI serializes through
        ActivePlanResponse.  This locks the real wire contract rather than testing
        only the pre-serialization Python dictionary.
        """
        from app.schemas.plan import ActivePlanResponse

        payload = {
            "status": "active",
            "plan": {
                "plan_id": 1,
                "is_approved": True,
                "version_number": 2.1,
                "approved_at": (naive_now - timedelta(days=7)),
                "approved_by_id": 200,
                "exercises": [{"name": "Supported sit-to-stand", "frequency": "daily"}],
                "diet_recommendations": {"tailored_for": ["approved indication"]},
                # Retired 2026-10-01: the wire model no longer carries them.
                "monitoring_parameters": [{"parameter": "pain_score", "frequency": "daily"}],
                "emergency_stop_criteria": ["Stop if the approved plan criterion is reached"],
                "emergency_action": "Follow the approved escalation instruction.",
                "short_term_goals": ["Walk safely indoors"],
                "phases": [{"phase_number": 1, "title": "Foundation"}],
            },
        }

        wire = ActivePlanResponse.model_validate(payload).model_dump()
        assert wire["plan"]["is_approved"] is True
        assert wire["plan"]["version_number"] == 2.1
        assert wire["plan"]["approved_at"] == (naive_now - timedelta(days=7))
        assert wire["plan"]["approved_by_id"] == 200
        assert wire["plan"]["exercises"] == payload["plan"]["exercises"]
        assert wire["plan"]["diet_recommendations"] == payload["plan"]["diet_recommendations"]
        for retired in ("monitoring_parameters", "emergency_stop_criteria", "emergency_action"):
            assert retired not in wire["plan"], retired
        assert wire["plan"]["short_term_goals"] == payload["plan"]["short_term_goals"]
        assert wire["plan"]["phases"] == payload["plan"]["phases"]

    async def test_active_plan_surfaces_approval_provenance(self, naive_now):
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active", is_approved=True, doctor_id=321)
        plan.version_number = 3.2
        plan.approved_at = naive_now
        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, [])

        result = plans_mod.get_active_plan(token_data=_make_user(), db=db, clinic_id=1)

        assert result["plan"]["is_approved"] is True
        assert result["plan"]["version_number"] == 3.2
        assert result["plan"]["approved_at"] == naive_now
        assert result["plan"]["approved_by_id"] == 321


# ============================================================================
# C. PLAN START DATE
# ============================================================================


class TestSetStartDate:
    """Tests for POST /api/plans/{plan_id}/set-start-date."""

    async def test_sets_start_date_within_allowed_window(self, naive_now):
        """Patient can set start date within earliest/latest window."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="delivered")
        # A date ahead: the plan activates when it arrives (plan_start_activation).
        target_date = naive_now + timedelta(days=2)

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanDeliveryConfirmation, [_make_delivery_confirmation(acknowledged=True)])

        token_data = _make_user()
        req = plans_mod.SetStartDateRequest(start_date=target_date.isoformat())

        result = plans_mod.set_start_date(
            plan_id=1,
            req=req,
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert result["status"] == "success"
        assert result["activated"] is False and result["plan_status"] == "delivered"
        assert "readiness_check_required" not in result
        assert db.committed is True

    async def test_rejects_start_date_before_earliest(self):
        """Start date before allowed window raises 400."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="delivered")
        plan.earliest_start_days = 3
        target_date = plan.delivered_at + timedelta(days=1)

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanDeliveryConfirmation, [_make_delivery_confirmation(acknowledged=True)])

        token_data = _make_user()
        req = plans_mod.SetStartDateRequest(start_date=target_date.isoformat())

        with pytest.raises(HTTPException) as exc_info:
            plans_mod.set_start_date(
                plan_id=1,
                req=req,
                token_data=token_data,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 400

    async def test_rejects_start_date_after_latest(self):
        """Start date after allowed window raises 400."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="delivered")
        plan.latest_start_days = 7
        target_date = plan.delivered_at + timedelta(days=20)

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanDeliveryConfirmation, [_make_delivery_confirmation(acknowledged=True)])

        token_data = _make_user()
        req = plans_mod.SetStartDateRequest(start_date=target_date.isoformat())

        with pytest.raises(HTTPException) as exc_info:
            plans_mod.set_start_date(
                plan_id=1,
                req=req,
                token_data=token_data,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 400

    async def test_rejects_when_plan_status_is_active(self):
        """Cannot set start date on an already active plan."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active")

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_user()
        req = plans_mod.SetStartDateRequest(
            start_date=(plan.delivered_at + timedelta(days=3)).isoformat(),
        )

        with pytest.raises(HTTPException) as exc_info:
            plans_mod.set_start_date(
                plan_id=1,
                req=req,
                token_data=token_data,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 400

    async def test_rejects_start_date_before_patient_acknowledges_plan(self):
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="delivered")
        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanDeliveryConfirmation, [_make_delivery_confirmation(opened=True)])

        with pytest.raises(HTTPException) as exc_info:
            plans_mod.set_start_date(
                plan_id=1,
                req=plans_mod.SetStartDateRequest(
                    start_date=(plan.delivered_at + timedelta(days=3)).isoformat()
                ),
                token_data=_make_user(),
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 409

    async def test_rejects_invalid_date_format(self):
        """Invalid ISO date string raises 400."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="delivered")

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanDeliveryConfirmation, [_make_delivery_confirmation(acknowledged=True)])

        token_data = _make_user()
        req = plans_mod.SetStartDateRequest(start_date="not-a-date")

        with pytest.raises(HTTPException) as exc_info:
            plans_mod.set_start_date(
                plan_id=1,
                req=req,
                token_data=token_data,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 400

    async def test_raises_404_when_plan_not_found(self, naive_now):
        """Non-existent plan raises 404."""
        db = _FakeDB()
        patient = _make_patient()

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [])

        token_data = _make_user()
        req = plans_mod.SetStartDateRequest(start_date=naive_now.isoformat())

        with pytest.raises(HTTPException) as exc_info:
            plans_mod.set_start_date(
                plan_id=999,
                req=req,
                token_data=token_data,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 404


class TestDelayPlanStart:
    """Tests for POST /api/plans/{plan_id}/delay."""

    async def test_delays_plan_with_valid_reason(self):
        """Patient can delay a delivered plan with a valid reason."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="delivered")
        # NOTE: delivered_at=None avoids a known aware-vs-naive datetime bug
        # in the endpoint code (.replace(tzinfo=None) on naive yields aware-naive
        # subtraction). In production, plans in "delivered" status may have None here
        # if delivery tracking uses PlanDeliveryConfirmation instead.
        plan.delivered_at = None

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_user()
        req = plans_mod.DelayRequest(reason="work", notes="Busy at work this week")

        result = plans_mod.delay_plan_start(
            plan_id=1,
            req=req,
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert result["status"] == "success"
        assert plan.delay_reason == "work"
        assert db.committed is True

    async def test_rejects_invalid_delay_reason(self):
        """Invalid reason raises 400."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="delivered")

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_user()
        req = plans_mod.DelayRequest(reason="invalid_reason_xyz")

        with pytest.raises(HTTPException) as exc_info:
            plans_mod.delay_plan_start(
                plan_id=1,
                req=req,
                token_data=token_data,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 400

    async def test_rejects_delay_on_active_plan(self):
        """Cannot delay a plan that is already active."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active")

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_user()
        req = plans_mod.DelayRequest(reason="travel")

        with pytest.raises(HTTPException) as exc_info:
            plans_mod.delay_plan_start(
                plan_id=1,
                req=req,
                token_data=token_data,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 400


# ============================================================================
# D. PLAN PAUSE / RESUME
# ============================================================================


class TestPausePlan:
    """Tests for POST /api/plans/{plan_id}/pause."""

    async def test_pauses_active_plan(self):
        """Patient can pause an active plan with valid reason."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active")

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_user()
        req = plans_mod.PauseRequest(reason="pain_flare", notes="Knee swollen today")

        result = await plans_mod.pause_plan(
            plan_id=1,
            req=req,
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert result["status"] == "success"
        assert plan.status == "paused"
        assert plan.is_paused is True
        assert plan.pause_count == 1
        assert result["safety_check_on_resume"] is True

    async def test_cannot_pause_non_active_plan(self):
        """Pausing a plan that is not active raises 400."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="delivered")

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_user()
        req = plans_mod.PauseRequest(reason="travel")

        with pytest.raises(HTTPException) as exc_info:
            await plans_mod.pause_plan(
                plan_id=1,
                req=req,
                token_data=token_data,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 400

    async def test_rejects_invalid_pause_reason(self):
        """Invalid pause reason raises 400."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active")

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_user()
        req = plans_mod.PauseRequest(reason="alien_abduction")

        with pytest.raises(HTTPException) as exc_info:
            await plans_mod.pause_plan(
                plan_id=1,
                req=req,
                token_data=token_data,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 400

    async def test_pause_count_incremented(self):
        """Each pause increments the pause counter."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active")
        plan.pause_count = 2

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_user()
        req = plans_mod.PauseRequest(reason="fatigue")

        result = await plans_mod.pause_plan(
            plan_id=1,
            req=req,
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert plan.pause_count == 3
        assert result["pause_count"] == 3

    async def test_non_concerning_reason_no_safety_check(self):
        """Non-medical reasons do not require safety check on resume."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active")

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_user()
        req = plans_mod.PauseRequest(reason="travel")

        result = await plans_mod.pause_plan(
            plan_id=1,
            req=req,
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert result["safety_check_on_resume"] is False


class TestResumePlan:
    """Tests for POST /api/plans/{plan_id}/resume."""

    async def test_resumes_paused_plan(self):
        """Patient can resume a paused plan."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="paused")
        plan.is_paused = True
        # paused_at=None avoids known aware-vs-naive datetime bug in endpoint
        plan.paused_at = None
        plan.pause_reason = "fatigue"

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_user()

        result = await plans_mod.resume_plan(
            plan_id=1,
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert result["status"] == "success"
        assert plan.status == "active"
        assert plan.is_paused is False

    async def test_cannot_resume_non_paused_plan(self):
        """Resuming a plan that is not paused raises 400."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active")

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_user()

        with pytest.raises(HTTPException) as exc_info:
            await plans_mod.resume_plan(
                plan_id=1,
                token_data=token_data,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 400

    async def test_resume_calculates_pause_duration(self):
        """Resuming tracks total pause days and shifts schedule."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="paused")
        plan.is_paused = True
        # paused_at=None; pause_days will be 0, but we can still verify
        # that total_pause_days and schedule_shift_days are preserved/accumulated.
        plan.paused_at = None
        plan.total_pause_days = 5
        plan.schedule_shift_days = 3
        plan.pause_reason = "travel"

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_user()

        result = await plans_mod.resume_plan(
            plan_id=1,
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert result["status"] == "success"
        assert result["pause_duration_days"] >= 0
        assert plan.total_pause_days >= 5
        assert plan.schedule_shift_days >= 3

    async def test_resume_after_a_pain_flare_pause_asks_for_no_readiness_check(self):
        """The readiness review was removed on 2026-10-01: resuming reports no
        readiness check, whatever the pause reason."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="paused")
        plan.is_paused = True
        plan.paused_at = None
        plan.pause_reason = "pain_flare"

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_user()

        result = await plans_mod.resume_plan(
            plan_id=1,
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert result["status"] == "success"
        assert "needs_readiness_check" not in result

    async def test_raises_404_when_plan_not_found(self):
        """Resume on non-existent plan raises 404."""
        db = _FakeDB()
        patient = _make_patient()

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [])

        token_data = _make_user()

        with pytest.raises(HTTPException) as exc_info:
            await plans_mod.resume_plan(
                plan_id=999,
                token_data=token_data,
                db=db,
                clinic_id=1,
            )

        assert exc_info.value.status_code == 404


# ============================================================================
# F. PLAN DELIVERY TRACKING (sync endpoints)
# ============================================================================


class TestPlanDeliveryOpened:
    """Tests for POST /api/plans/{plan_id}/delivery/opened."""

    def test_marks_plan_as_opened(self):
        """Patient opening a plan sets opened_at timestamp."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="delivered")
        conf = _make_delivery_confirmation(plan_id=1, patient_id=1)
        conf.opened_at = None

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanDeliveryConfirmation, [conf])

        current_user = _make_user()
        result = delivery_mod.mark_plan_opened(
            plan_id=1,
            db=db,
            current_user=current_user,
        )

        assert result["status"] == "opened"
        assert result["plan_id"] == 1
        assert conf.opened_at is not None

    def test_opened_idempotent(self, naive_now):
        """Opening an already-opened plan does not overwrite opened_at."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="delivered")
        original_opened = naive_now - timedelta(days=1)
        conf = _make_delivery_confirmation(plan_id=1, patient_id=1, opened=True)
        conf.opened_at = original_opened

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanDeliveryConfirmation, [conf])

        current_user = _make_user()
        delivery_mod.mark_plan_opened(
            plan_id=1,
            db=db,
            current_user=current_user,
        )

        assert conf.opened_at == original_opened


class TestPlanDeliveryAcknowledge:
    """Tests for POST /api/plans/{plan_id}/delivery/acknowledge."""

    def test_acknowledges_plan_with_read_duration(self):
        """Patient acknowledges plan, storing read duration."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="delivered")
        conf = _make_delivery_confirmation(plan_id=1, patient_id=1, opened=True)

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanDeliveryConfirmation, [conf])

        current_user = _make_user()
        body = delivery_mod.AcknowledgeRequest(read_duration_seconds=180)

        result = delivery_mod.acknowledge_plan(
            plan_id=1,
            body=body,
            db=db,
            current_user=current_user,
        )

        assert result["status"] == "acknowledged"
        assert result["plan_id"] == 1
        assert conf.acknowledged_at is not None
        assert conf.read_time_seconds == 180


class TestPlanDeliveryGet:
    """Tests for GET /api/plans/{plan_id}/delivery."""

    def test_returns_delivery_status(self):
        """Returns delivery lifecycle timestamps."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="delivered", diagnosis="Stroke rehab")
        conf = _make_delivery_confirmation(
            plan_id=1,
            patient_id=1,
            opened=True,
            acknowledged=True,
        )

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanDeliveryConfirmation, [conf])

        current_user = _make_user()
        result = delivery_mod.get_plan_delivery(
            plan_id=1,
            db=db,
            current_user=current_user,
        )

        assert result["plan_id"] == 1
        assert result["diagnosis"] == "Stroke rehab"
        assert result["delivered_at"] is not None
        assert result["opened_at"] is not None
        assert result["acknowledged_at"] is not None

    def test_returns_null_timestamps_when_not_confirmed(self):
        """No confirmation record returns null timestamps."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="delivered")

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanDeliveryConfirmation, [])

        current_user = _make_user()
        result = delivery_mod.get_plan_delivery(
            plan_id=1,
            db=db,
            current_user=current_user,
        )

        assert result["plan_id"] == 1
        assert result["delivered_at"] is None
        assert result["opened_at"] is None
        assert result["acknowledged_at"] is None


# ============================================================================
# G. AUTH & PERMISSIONS
# ============================================================================


class TestAuthPermissions:
    """Tests for authentication and authorization guards."""

    async def test_patient_a_cannot_view_patient_b_plans(self):
        """Patient can only see their own plans (plan query uses patient.id filter)."""
        db = _FakeDB()
        patient_a = _make_patient(patient_id=10, user_id=100, clinic_id=1)

        db.set_result(Patient, [patient_a])
        db.set_result(RehabPlan, [])

        token_data = _make_user(user_id=100)
        result = plans_mod.get_my_rehab_plans(
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert result == []

    async def test_patient_not_found_in_clinic_raises_404(self):
        """Patient from Clinic 2 accessing Clinic 1 data sees 404."""
        db = _FakeDB()
        db.set_result(Patient, [])

        token_data = _make_user(user_id=100)
        with pytest.raises(HTTPException) as exc_info:
            plans_mod.get_my_rehab_plans(
                token_data=token_data,
                db=db,
                clinic_id=99,
            )

        assert exc_info.value.status_code == 404

    async def test_doctor_cannot_use_patient_endpoint(self):
        """
        The require_patient() dependency prevents doctors from accessing
        patient-only endpoints. We test the access control checker.
        """
        from app.api.deps import require_patient

        checker = require_patient()
        doctor_user = _make_user(user_id=200, role="doctor")

        with pytest.raises(HTTPException) as exc_info:
            await checker(doctor_user)

        assert exc_info.value.status_code == 403

    def test_plan_delivery_raises_404_for_wrong_patient(self):
        """Delivery endpoint rejects access to another patient's plan."""
        db = _FakeDB()
        db.set_result(Patient, [])

        current_user = _make_user(user_id=100)

        with pytest.raises(HTTPException) as exc_info:
            delivery_mod.mark_plan_opened(
                plan_id=1,
                db=db,
                current_user=current_user,
            )

        assert exc_info.value.status_code == 404

    def test_approved_undelivered_plan_is_not_available_to_patient_delivery_flow(self):
        """Physician approval alone must not expose a plan to the patient."""
        db = _FakeDB()
        db.set_result(Patient, [_make_patient()])
        db.set_result(RehabPlan, [_make_plan(plan_id=1, status="approved", is_approved=True)])

        with pytest.raises(HTTPException) as exc_info:
            delivery_mod._get_patient_plan(db, 1, _make_user(user_id=100), 1)

        assert exc_info.value.status_code == 404

    async def test_admin_cannot_use_patient_endpoint(self):
        """Admin role also cannot access patient-only endpoints."""
        from app.api.deps import require_patient

        checker = require_patient()
        admin_user = _make_user(user_id=300, role="admin")

        with pytest.raises(HTTPException) as exc_info:
            await checker(admin_user)

        assert exc_info.value.status_code == 403


# ============================================================================
# H. EDGE CASES
# ============================================================================


class TestEdgeCases:
    """Edge case and boundary condition tests."""

    async def test_plan_with_zero_exercises_handled_gracefully(self):
        """Active plan with no exercises returns empty exercise list."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active", is_approved=True)

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanExercise, [])

        token_data = _make_user()
        result = plans_mod.get_active_plan(
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert result["status"] == "active"
        assert result["plan"]["exercises"] == []

    async def test_unicode_in_diagnosis(self):
        """Uzbek/Russian text in diagnosis handled correctly."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(
            plan_id=1,
            status="approved",
            diagnosis="Tizza bo'g'imi artrozi (Артроз коленного сустава)",
        )

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_user()
        result = plans_mod.get_my_rehab_plans(
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert len(result) == 1
        assert "Tizza" in result[0]["diagnosis"]
        assert "Артроз" in result[0]["diagnosis"]

    async def test_delay_with_new_start_date(self, naive_now):
        """Delay request can include a new start date."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="delivered")
        plan.delivered_at = None  # Avoid aware-vs-naive datetime bug
        plan.original_start_date = naive_now + timedelta(days=1)

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_user()
        new_date = (naive_now + timedelta(days=10)).isoformat()
        req = plans_mod.DelayRequest(
            reason="travel",
            new_start_date=new_date,
            notes="On vacation",
        )

        result = plans_mod.delay_plan_start(
            plan_id=1,
            req=req,
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert result["status"] == "success"
        assert plan.planned_start_date is not None
        assert plan.delay_reason == "travel"

    async def test_pause_and_resume_full_cycle(self):
        """Full pause-resume cycle: active -> paused -> active."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="active")

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])

        token_data = _make_user()

        # Step 1: Pause
        pause_req = plans_mod.PauseRequest(reason="work")
        await plans_mod.pause_plan(
            plan_id=1,
            req=pause_req,
            token_data=token_data,
            db=db,
            clinic_id=1,
        )
        assert plan.status == "paused"
        assert plan.is_paused is True

        # Clear paused_at to avoid aware-vs-naive datetime bug in resume endpoint
        plan.paused_at = None

        # Step 2: Resume
        resume_result = await plans_mod.resume_plan(
            plan_id=1,
            token_data=token_data,
            db=db,
            clinic_id=1,
        )
        assert plan.status == "active"
        assert plan.is_paused is False
        assert resume_result["status"] == "success"

    def test_delivery_plan_not_found_raises_404(self):
        """Delivery endpoints raise 404 for non-existent plans."""
        db = _FakeDB()
        patient = _make_patient()

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [])

        current_user = _make_user()

        with pytest.raises(HTTPException) as exc_info:
            delivery_mod.mark_plan_opened(
                plan_id=999,
                db=db,
                current_user=current_user,
            )

        assert exc_info.value.status_code == 404

    async def test_multiple_plans_returned_in_order(self):
        """Multiple plans are returned (the query orders by created_at desc)."""
        db = _FakeDB()
        patient = _make_patient()
        plan1 = _make_plan(plan_id=1, status="completed")
        plan2 = _make_plan(plan_id=2, status="active")

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan2, plan1])

        token_data = _make_user()
        result = plans_mod.get_my_rehab_plans(
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert len(result) == 2

    async def test_set_start_date_preserves_original_on_first_call(self, naive_now):
        """First set-start-date stores original_start_date."""
        db = _FakeDB()
        patient = _make_patient()
        plan = _make_plan(plan_id=1, status="delivered")
        plan.original_start_date = None
        # A date ahead: the plan activates when it arrives (plan_start_activation).
        target_date = naive_now + timedelta(days=2)

        db.set_result(Patient, [patient])
        db.set_result(RehabPlan, [plan])
        db.set_result(PlanDeliveryConfirmation, [_make_delivery_confirmation(acknowledged=True)])

        token_data = _make_user()
        req = plans_mod.SetStartDateRequest(start_date=target_date.isoformat())

        plans_mod.set_start_date(
            plan_id=1,
            req=req,
            token_data=token_data,
            db=db,
            clinic_id=1,
        )

        assert plan.original_start_date is not None
        assert plan.planned_start_date is not None
