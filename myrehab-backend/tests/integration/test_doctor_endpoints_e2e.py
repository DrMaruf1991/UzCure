from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_user
from app.api.deps.tenant import get_current_clinic_id, resolve_clinic
from app.api.endpoints.doctor import router as doctor_dashboard_router
from app.api.endpoints.doctor_analytics import router as doctor_analytics_router
from app.api.endpoints.doctor_clinic_requests import router as doctor_clinic_requests_router
from app.api.endpoints.doctor_education import router as doctor_education_router
from app.api.endpoints.doctor_profiles import router as doctor_profiles_router
from app.api.endpoints.doctor_workload import router as doctor_workload_router
from app.db.database import Base, get_db
from app.models.clinic import Clinic
from app.models.daily_log import DailyLog
from app.models.daily_task import DailyTask
from app.models.doctor import Doctor
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_review import DoctorReview
from app.models.patient import Patient
from app.models.patient_medication import PatientMedication
from app.models.notification import Notification  # noqa: F401 - register table metadata
from app.models.rehab_plan import RehabPlan
from app.models.user import User
from tests.conftest_sqlite_helper import create_all_sqlite_safe, drop_all_sqlite_safe

TEST_DATABASE_URL = "sqlite://"
engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

app = FastAPI()
app.include_router(doctor_dashboard_router, prefix="/api/doctor")
app.include_router(doctor_workload_router, prefix="/api/doctor-workload")
app.include_router(doctor_analytics_router, prefix="/api/doctor-analytics")
app.include_router(doctor_clinic_requests_router, prefix="/api/doctors")
app.include_router(doctor_profiles_router, prefix="/api/doctors")
app.include_router(doctor_education_router, prefix="/api")

CLINIC_ID = 1
SECOND_CLINIC_ID = 2
THIRD_CLINIC_ID = 3
FOURTH_CLINIC_ID = 4
DOCTOR_USER_ID = 501
DOCTOR_PUBLIC_SLUG = "dr-house"


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


def override_get_current_user_doctor(db=Depends(get_db)):
    return db.query(User).filter(User.id == DOCTOR_USER_ID).first()


def override_get_current_clinic_id():
    return CLINIC_ID


def override_resolve_clinic():
    return SimpleNamespace(id=CLINIC_ID, name="Main Clinic", slug="main-clinic", is_active=True)


def _setup_overrides() -> None:
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user_doctor
    app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id
    app.dependency_overrides[resolve_clinic] = override_resolve_clinic


def _teardown_db() -> None:
    app.dependency_overrides.clear()
    drop_all_sqlite_safe(engine, Base)


def _reset_schema() -> None:
    drop_all_sqlite_safe(engine, Base)
    create_all_sqlite_safe(engine, Base)


def _make_user(user_id: int, role: str, full_name: str) -> User:
    user = User(id=user_id, role=role, is_active=True, hashed_password="x")
    user.full_name = full_name
    return user


def _seed_doctor_core_data(db, include_secondary_membership: bool = True):
    now = datetime.now(timezone.utc)

    db.merge(Clinic(id=CLINIC_ID, name="Main Clinic", slug="main-clinic", is_active=True))
    db.merge(
        Clinic(id=SECOND_CLINIC_ID, name="Second Clinic", slug="second-clinic", is_active=True)
    )
    db.merge(Clinic(id=THIRD_CLINIC_ID, name="Third Clinic", slug="third-clinic", is_active=True))
    db.merge(
        Clinic(id=FOURTH_CLINIC_ID, name="Fourth Clinic", slug="fourth-clinic", is_active=True)
    )

    db.merge(_make_user(DOCTOR_USER_ID, "doctor", "Dr. House"))
    db.merge(_make_user(801, "doctor", "Dr. Public"))
    db.merge(_make_user(901, "patient", "Ali Rehab"))
    db.merge(_make_user(902, "patient", "Vali Rehab"))
    db.merge(_make_user(903, "patient", "Sami Rehab"))

    db.merge(
        Doctor(
            user_id=DOCTOR_USER_ID,
            specialty="neurology",
            # MyHub content requires a verified specialty (backend-o4-myhub-specialty-scoping).
            specialty_status="verified",
            is_verified=True,
            is_public_profile=True,
            public_slug=DOCTOR_PUBLIC_SLUG,
            rating_avg=4.8,
            review_count=12,
            experience_years=9,
        )
    )
    db.merge(
        Doctor(
            user_id=801,
            specialty="orthopedics",
            is_verified=True,
            is_public_profile=True,
            public_slug="dr-public",
            rating_avg=4.6,
            review_count=5,
        )
    )

    db.merge(
        DoctorClinicMembership(
            doctor_user_id=DOCTOR_USER_ID,
            clinic_id=CLINIC_ID,
            status="active",
            initiated_by="admin",
            is_primary_membership=True,
        )
    )
    if include_secondary_membership:
        db.merge(
            DoctorClinicMembership(
                doctor_user_id=DOCTOR_USER_ID,
                clinic_id=SECOND_CLINIC_ID,
                status="active",
                initiated_by="admin",
                is_primary_membership=False,
            )
        )
    db.merge(
        DoctorClinicMembership(
            doctor_user_id=801,
            clinic_id=CLINIC_ID,
            status="active",
            initiated_by="admin",
            is_primary_membership=True,
        )
    )

    p1 = Patient(user_id=901, clinic_id=CLINIC_ID, enrollment_status="active", diagnosis="Stroke")
    p2 = Patient(user_id=902, clinic_id=CLINIC_ID, enrollment_status="active", diagnosis="ACL")
    p3 = Patient(
        user_id=903, clinic_id=CLINIC_ID, enrollment_status="active", diagnosis="Back pain"
    )
    db.add_all([p1, p2, p3])
    db.flush()

    db.add_all(
        [
            DoctorPatient(
                doctor_id=DOCTOR_USER_ID,
                patient_id=p1.id,
                clinic_id=CLINIC_ID,
                role="primary",
                status="active",
            ),
            DoctorPatient(
                doctor_id=DOCTOR_USER_ID,
                patient_id=p2.id,
                clinic_id=CLINIC_ID,
                role="primary",
                status="active",
            ),
            DoctorPatient(
                doctor_id=DOCTOR_USER_ID,
                patient_id=p3.id,
                clinic_id=CLINIC_ID,
                role="consultant",
                status="active",
            ),
        ]
    )

    plan_active = RehabPlan(
        clinic_id=CLINIC_ID,
        patient_id=p1.id,
        doctor_id=DOCTOR_USER_ID,
        diagnosis="Stroke rehab",
        status="active",
        is_current_version=True,
        is_approved=True,
        approved_at=now - timedelta(days=1),
        approved_by_id=DOCTOR_USER_ID,
        ai_provider="claude",
        ai_confidence_level="93%",
        safety_verdict="OK",
        risk_level="low",
        duration_weeks=8,
        version_number=1.0,
    )
    plan_pending = RehabPlan(
        clinic_id=CLINIC_ID,
        patient_id=p2.id,
        doctor_id=DOCTOR_USER_ID,
        diagnosis="ACL rehab",
        status="pending_approval",
        is_current_version=True,
        is_approved=False,
        ai_provider="gpt4o",
        ai_confidence_level="88%",
        safety_verdict="RESTRICT",
        risk_level="moderate",
        duration_weeks=6,
        version_number=1.0,
    )
    plan_draft = RehabPlan(
        clinic_id=CLINIC_ID,
        patient_id=p3.id,
        doctor_id=DOCTOR_USER_ID,
        diagnosis="Lumbar pain",
        status="draft",
        is_current_version=True,
        is_approved=False,
        ai_provider="manual_draft",
        ai_confidence_level="manual",
        duration_weeks=4,
        version_number=1.0,
    )
    db.add_all([plan_active, plan_pending, plan_draft])
    db.flush()

    today = date.today()
    db.add_all(
        [
            DailyTask(
                patient_id=p1.id,
                clinic_id=CLINIC_ID,
                plan_id=plan_active.id,
                plan_exercise_id=1,
                exercise_name="Sit to stand",
                scheduled_date=today,
                status="completed",
            ),
            DailyTask(
                patient_id=p1.id,
                clinic_id=CLINIC_ID,
                plan_id=plan_active.id,
                plan_exercise_id=2,
                exercise_name="Step up",
                scheduled_date=today - timedelta(days=1),
                status="completed",
            ),
            DailyTask(
                patient_id=p2.id,
                clinic_id=CLINIC_ID,
                plan_id=plan_pending.id,
                plan_exercise_id=3,
                exercise_name="Quad set",
                scheduled_date=today,
                status="pending",
            ),
            DailyTask(
                patient_id=p2.id,
                clinic_id=CLINIC_ID,
                plan_id=plan_pending.id,
                plan_exercise_id=4,
                exercise_name="Heel slide",
                scheduled_date=today - timedelta(days=1),
                status="completed",
            ),
        ]
    )

    db.add_all(
        [
            DailyLog(patient_id=p1.id, log_date=today, pain_score=3),
            DailyLog(patient_id=p2.id, log_date=today, pain_score=7),
        ]
    )

    db.add_all(
        [
            PatientMedication(
                patient_id=p2.id,
                clinic_id=CLINIC_ID,
                drug_name="Aspirin",
                drug_class="N02B",
                is_active=True,
            ),
            PatientMedication(
                patient_id=p2.id,
                clinic_id=CLINIC_ID,
                drug_name="Warfarin",
                drug_class="B01A",
                is_active=True,
            ),
        ]
    )
    db.add(
        DoctorReview(
            doctor_user_id=DOCTOR_USER_ID,
            patient_id=p1.id,
            clinic_id=CLINIC_ID,
            rating=5,
            feedback_summary="Very attentive doctor",
            is_public=True,
            is_anonymized=True,
        )
    )

    db.commit()
    return {"patient_1_id": p1.id, "patient_2_id": p2.id, "patient_3_id": p3.id}


def test_doctor_dashboard_surface_endpoints_e2e():
    _reset_schema()
    try:
        db = TestingSessionLocal()
        ids = _seed_doctor_core_data(db)
        db.close()

        _setup_overrides()
        client = TestClient(app)

        dashboard = client.get("/api/doctor/dashboard")
        patients = client.get("/api/doctor/patients")
        safety_results = client.get("/api/doctor/safety-results")
        approvals = client.get("/api/doctor/approvals")
        journey = client.get("/api/doctor/patient-journey")
        workspace = client.get("/api/doctor/plan-workspace")
        revenue = client.get("/api/doctor/revenue-overview")

        create_draft = client.post(
            "/api/doctor/plan-workspace",
            json={
                "patient_id": ids["patient_3_id"],
                "diagnosis": "Cervical strain",
                "rehabilitation_goals": "Pain-free daily movements",
                "medical_constraints": "No heavy lifting",
            },
        )

        assert dashboard.status_code == 200
        assert dashboard.json()["metrics"]["my_patients"] >= 3

        assert patients.status_code == 200
        assert patients.json()["metrics"]["total_patients"] >= 3

        assert safety_results.status_code == 200
        assert safety_results.json()["metrics"]["total"] >= 1

        assert approvals.status_code == 200
        assert approvals.json()["metrics"]["pending_approvals"] >= 1

        assert journey.status_code == 200
        assert journey.json()["pagination"]["total"] >= 1

        assert workspace.status_code == 200
        assert workspace.json()["metrics"]["total_plans"] >= 3

        assert revenue.status_code == 200
        assert "trend" in revenue.json()

        assert create_draft.status_code == 201
        assert create_draft.json()["status"] == "draft"
    finally:
        _teardown_db()


def test_doctor_workload_and_analytics_endpoints_e2e():
    _reset_schema()
    try:
        db = TestingSessionLocal()
        ids = _seed_doctor_core_data(db)
        db.close()

        _setup_overrides()
        client = TestClient(app)

        workload = client.get("/api/doctor-workload/")
        patient_risk = client.get(f"/api/doctor-workload/patient/{ids['patient_2_id']}")
        analytics = client.get("/api/doctor-analytics/summary")

        assert workload.status_code == 200
        assert workload.json()["total_patients"] >= 3
        assert isinstance(workload.json()["patients"], list)

        assert patient_risk.status_code == 200
        assert patient_risk.json()["patient_id"] == ids["patient_2_id"]

        assert analytics.status_code == 200
        assert analytics.json()["total_patients"] >= 3
        assert len(analytics.json()["weekly_compliance"]) == 7
        # Machine dates for the day axis (backend-o4-analytics-week-starts-timezone).
        from app.core.clinic_time import clinic_today

        day_dates = analytics.json()["day_dates"]
        assert len(day_dates) == 7 and day_dates[-1] == clinic_today().isoformat()
        assert analytics.json()["time_zone"] == "Asia/Tashkent"
    finally:
        _teardown_db()


def test_doctor_workload_surfaces_durable_unreviewed_task_safety_flag():
    """A plan-threshold breach must reach the assigned doctor's real queue.

    This deliberately creates no Notification row: clinician visibility must
    survive notification-router or push delivery failure by deriving the work
    item from the patient record itself.
    """
    _reset_schema()
    try:
        db = TestingSessionLocal()
        ids = _seed_doctor_core_data(db)
        task = db.query(DailyTask).filter(DailyTask.patient_id == ids["patient_1_id"]).first()
        task.status = "flagged"
        task.red_flag_triggered = True
        task.red_flag_reason = "Patient-specific plan threshold exceeded"
        db.commit()
        task_id = task.id
        db.close()

        _setup_overrides()
        client = TestClient(app)
        response = client.get("/api/doctor-workload/")

        assert response.status_code == 200
        patient = next(
            item
            for item in response.json()["patients"]
            if item["patient_id"] == ids["patient_1_id"]
        )
        assert patient["unreviewed_task_safety_flags"] == 1
        assert patient["task_safety_flags"][0]["task_id"] == task_id
        assert patient["top_concern_code"] == "task_safety_flags"
        assert patient["risk_level"] == "high"

        missing_disposition = client.post(
            f"/api/doctor-workload/task-safety-flags/{task_id}/review"
        )
        assert missing_disposition.status_code == 422

        app.dependency_overrides[get_current_clinic_id] = lambda: SECOND_CLINIC_ID
        cross_clinic = client.post(
            f"/api/doctor-workload/task-safety-flags/{task_id}/review",
            json={"disposition": "continue_current_plan"},
        )
        assert cross_clinic.status_code == 404
        app.dependency_overrides[get_current_clinic_id] = override_get_current_clinic_id

        reviewed = client.post(
            f"/api/doctor-workload/task-safety-flags/{task_id}/review",
            json={"disposition": "continue_current_plan"},
        )
        assert reviewed.status_code == 200
        assert reviewed.json()["task_id"] == task_id
        assert reviewed.json()["reviewed_by"] == DOCTOR_USER_ID
        assert reviewed.json()["disposition"] == "continue_current_plan"

        refreshed = client.get("/api/doctor-workload/")
        patient = next(
            item
            for item in refreshed.json()["patients"]
            if item["patient_id"] == ids["patient_1_id"]
        )
        assert patient["unreviewed_task_safety_flags"] == 0
        assert patient["risk_level"] == "low"
    finally:
        _teardown_db()


def test_doctor_clinic_requests_endpoints_e2e():
    _reset_schema()
    try:
        db = TestingSessionLocal()
        _seed_doctor_core_data(db, include_secondary_membership=False)

        # One pending admin invitation for accept flow.
        invitation_accept = DoctorClinicMembership(
            doctor_user_id=DOCTOR_USER_ID,
            clinic_id=SECOND_CLINIC_ID,
            status="invited",
            initiated_by="admin",
        )
        db.add(invitation_accept)

        # Separate invitation for reject flow.
        invitation_reject = DoctorClinicMembership(
            doctor_user_id=DOCTOR_USER_ID,
            clinic_id=THIRD_CLINIC_ID,
            status="invited",
            initiated_by="admin",
            title="Consultant",
        )
        db.add(invitation_reject)

        # Existing non-active membership should be reopened by POST /join-requests.
        reopen_membership = DoctorClinicMembership(
            doctor_user_id=DOCTOR_USER_ID,
            clinic_id=FOURTH_CLINIC_ID,
            status="rejected",
            initiated_by="admin",
        )
        db.add(reopen_membership)
        db.commit()

        accept_id = invitation_accept.id
        invitation_reject_id = invitation_reject.id
        reopen_membership_id = reopen_membership.id
        db.close()

        _setup_overrides()
        client = TestClient(app)

        clinics = client.get("/api/doctors/clinics")
        create_request = client.post(
            "/api/doctors/join-requests", json={"clinic_id": FOURTH_CLINIC_ID}
        )
        my_requests = client.get("/api/doctors/join-requests")
        canonical_incoming = client.get(
            "/api/doctors/join-requests?scope=incoming&status_filter=invited"
        )
        accept = client.post(f"/api/doctors/invitations/{accept_id}/accept")
        reject = client.post(f"/api/doctors/invitations/{invitation_reject_id}/reject")

        assert clinics.status_code == 200
        assert isinstance(clinics.json()["clinics"], list)
        clinic_ids = {item["id"] for item in clinics.json()["clinics"]}
        assert CLINIC_ID not in clinic_ids
        assert SECOND_CLINIC_ID in clinic_ids

        assert create_request.status_code == 201
        assert create_request.json()["status"] == "invited"
        assert create_request.json()["id"] == reopen_membership_id
        assert create_request.json()["initiated_by"] == "doctor"
        assert create_request.json()["direction"] == "outgoing"

        assert my_requests.status_code == 200
        assert my_requests.json()["total"] >= 1
        directions = {row["direction"] for row in my_requests.json()["requests"]}
        assert "outgoing" in directions
        assert "incoming" in directions

        assert canonical_incoming.status_code == 200
        assert canonical_incoming.json()["total"] >= 1
        assert all(
            item["direction"] == "incoming" for item in canonical_incoming.json()["requests"]
        )

        assert accept.status_code == 200
        assert accept.json()["status"] == "active"
        assert accept.json()["direction"] == "incoming"

        assert reject.status_code == 200
        assert reject.json()["success"] is True

        db = TestingSessionLocal()
        reopened = (
            db.query(DoctorClinicMembership)
            .filter(DoctorClinicMembership.id == reopen_membership_id)
            .first()
        )
        rejected = (
            db.query(DoctorClinicMembership)
            .filter(DoctorClinicMembership.id == invitation_reject_id)
            .first()
        )
        db.close()

        assert reopened is not None
        assert reopened.status == "invited"
        assert reopened.initiated_by == "doctor"

        assert rejected is not None
        assert rejected.status == "rejected"
    finally:
        _teardown_db()


def test_doctor_profile_endpoints_e2e():
    _reset_schema()
    try:
        db = TestingSessionLocal()
        _seed_doctor_core_data(db)
        db.close()

        _setup_overrides()
        client = TestClient(app)

        my_profile = client.get("/api/doctors/me/profile")
        visibility = client.patch(
            "/api/doctors/me/profile/visibility", json={"is_public_profile": True}
        )
        update_profile = client.put(
            "/api/doctors/me/profile",
            json={
                "full_name": "Dr. Gregory House",
                "specialty": "internal medicine",
                "bio": "Clinical diagnostics specialist",
                "experience_years": 12,
                "portfolio_summary": "Complex case management",
            },
        )
        switch_clinic = client.post(f"/api/doctors/me/clinics/{SECOND_CLINIC_ID}/switch")
        public_list = client.get("/api/doctors/public")
        public_detail = client.get(f"/api/doctors/public/{DOCTOR_PUBLIC_SLUG}")

        assert my_profile.status_code == 200
        assert my_profile.json()["doctor_user_id"] == DOCTOR_USER_ID

        assert visibility.status_code == 200
        assert visibility.json()["is_public_profile"] is True

        assert update_profile.status_code == 200
        assert update_profile.json()["full_name"] == "Dr. Gregory House"

        assert switch_clinic.status_code == 200
        assert switch_clinic.json()["current_clinic_id"] == SECOND_CLINIC_ID

        assert public_list.status_code == 200
        assert any(item["public_slug"] == DOCTOR_PUBLIC_SLUG for item in public_list.json())

        assert public_detail.status_code == 200
        assert public_detail.json()["public_slug"] == DOCTOR_PUBLIC_SLUG
    finally:
        _teardown_db()


def test_doctor_education_endpoints_e2e(monkeypatch):
    _reset_schema()
    try:
        db = TestingSessionLocal()
        _seed_doctor_core_data(db)
        db.close()

        now = datetime.now(timezone.utc)
        monkeypatch.setattr(
            "app.api.endpoints.doctor_education._resolve_doctor_profile_id",
            lambda db, current_user, clinic_id: 77,
        )
        monkeypatch.setattr(
            "app.api.endpoints.doctor_education.get_doctor_journal_feed_with_pipeline",
            lambda db, doctor_id, specialty, country=None, limit=20, scope=None: [
                {
                    "id": 1,
                    "doctor_id": doctor_id,
                    "title": "New ACL Rehab Study",
                    "retraction_status": "CLEAR",
                    "is_read": False,
                    "is_saved": False,
                    "created_at": now,
                }
            ],
        )
        monkeypatch.setattr(
            "app.api.endpoints.doctor_education.mark_journal_read",
            lambda db, feed_id, doctor_id, scope=None: {
                "id": feed_id,
                "doctor_id": doctor_id,
                "title": "New ACL Rehab Study",
                "retraction_status": "CLEAR",
                "is_read": True,
                "is_saved": False,
                "read_at": now,
                "created_at": now,
            },
        )
        monkeypatch.setattr(
            "app.api.endpoints.doctor_education.get_doctor_board_questions",
            lambda db, doctor_id, limit, scope=None: [
                {
                    "id": 10,
                    "doctor_id": doctor_id,
                    "question_en": "First-line rehab progression?",
                    "is_answered": False,
                    "created_at": now,
                }
            ],
        )
        monkeypatch.setattr(
            "app.api.endpoints.doctor_education.submit_board_question_answer",
            lambda db, question_id, doctor_id, selected_option, scope=None: SimpleNamespace(
                is_correct=True,
                correct_option="B",
                explanation_en="Progressive loading is recommended.",
            ),
        )
        monkeypatch.setattr(
            "app.api.endpoints.doctor_education.get_doctor_study_stats",
            lambda db, doctor_id: {
                "id": 1,
                "doctor_id": doctor_id,
                "streak_days": 4,
                "total_answered": 12,
                "accuracy_percent": 83.3,
                "weakest_topic": "neuro",
                "last_study_date": now,
                "created_at": now,
                "updated_at": now,
            },
        )

        _setup_overrides()
        client = TestClient(app)

        journal = client.get("/api/doctor/education/journal-feed")
        read_feed = client.post("/api/doctor/education/journal-feed/1/read")
        questions = client.get("/api/doctor/education/board-questions")
        answer = client.post(
            "/api/doctor/education/board-questions/10/answer", json={"selected_option": "B"}
        )
        stats = client.get("/api/doctor/education/stats")

        assert journal.status_code == 200
        assert journal.json()[0]["title"] == "New ACL Rehab Study"

        assert read_feed.status_code == 200
        assert read_feed.json()["is_read"] is True

        assert questions.status_code == 200
        assert questions.json()[0]["id"] == 10

        assert answer.status_code == 200
        assert answer.json()["is_correct"] is True

        assert stats.status_code == 200
        assert stats.json()["study_streak_days"] == 4
    finally:
        _teardown_db()
