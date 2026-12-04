import os
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_patient_html_contracts.db")
os.environ.setdefault("ENVIRONMENT", "test")

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints.patient_medications import get_my_medications, get_patient_medications
from app.api.endpoints.patient_labs import get_my_labs_dashboard, get_patient_labs
from app.api.endpoints.patient_symptoms import (
    SymptomLogCreate,
    _build_symptom_severity,
    get_symptom_history,
    get_today_symptoms,
    log_symptom,
)
from app.api.endpoints.patient_vitals import VitalSignCreate, create_vital_sign
from app.api.endpoints.teleconsult import (
    TeleconsultBookRequest,
    TeleconsultDecisionRequest,
    book_teleconsult_session,
    decide_teleconsult_booking,
    get_doctor_teleconsult_sessions,
)
from app.models.clinic import Clinic
from app.models.adverse_event import AdverseEvent
from app.models.daily_log import DailyLog
from app.models.doctor_patient import DoctorPatient
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.notification import Notification, NotificationCoalesceQueue, NotificationDedupKey
from app.models.patient import Patient
from app.models.patient_lab_result import PatientLabResult
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.patient_medication import PatientMedication
from app.models.medication_intake_log import MedicationIntakeLog
from app.models.patient_vital_sign import PatientVitalSign
from app.models.rehab_plan import RehabPlan
from app.models.teleconsultation import TeleconsultSession
from app.models.user import User


# F-07: the PostgreSQL run of these contracts reads TEST_DATABASE_URL, the one variable the
# gate exports (it read PATIENT_HTML_CONTRACT_DATABASE_URL, which nothing set). Without it, SQLite.
_contract_database_url = os.environ.get("TEST_DATABASE_URL")
if _contract_database_url:
    engine = create_engine(_contract_database_url)
else:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
TestingSessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    expire_on_commit=False,
)

TEST_TABLES = [
    Clinic.__table__,
    User.__table__,
    Patient.__table__,
    RehabPlan.__table__,
    PatientEnrollmentEvent.__table__,
    PatientMedication.__table__,
    MedicationIntakeLog.__table__,
    PatientLabResult.__table__,
    PatientVitalSign.__table__,
    DailyLog.__table__,
    AdverseEvent.__table__,
    Notification.__table__,
    NotificationCoalesceQueue.__table__,
    NotificationDedupKey.__table__,
    DoctorPatient.__table__,
    DoctorPatientAssignmentEvent.__table__,
    TeleconsultSession.__table__,
]


def setup_function():
    if engine.dialect.name == "postgresql":
        # The shared migrated database carries the native-media history guard; a raw
        # TRUNCATE ... CASCADE reaches managed_media_objects and is (correctly) refused.
        # The suite's fixture cleanup is the one sanctioned path that keeps the guard.
        from tests.conftest import _pg_fixture_truncate

        _pg_fixture_truncate(engine, [table.name for table in TEST_TABLES])
    else:
        drop_tables(engine, TEST_TABLES)
        create_tables(engine, TEST_TABLES)


def _seed_patient_context():
    db = TestingSessionLocal()
    clinic = Clinic(name="Test Clinic", slug="test-clinic", address="Test", is_active=True)
    db.add(clinic)
    db.flush()

    user = User(role="patient", is_active=True, phone="+998900000001", full_name="HTML Patient")
    db.add(user)
    db.flush()

    patient = Patient(
        clinic_id=clinic.id,
        user_id=user.id,
        enrollment_status="active",
    )
    db.add(patient)
    db.commit()
    return db, clinic, user, patient


def _seed_assigned_doctor(db, clinic, patient):
    doctor_user = User(
        role="doctor", is_active=True, phone="+998900000099", full_name="Assigned Doctor"
    )
    db.add(doctor_user)
    db.flush()
    db.add(
        DoctorPatient(
            clinic_id=clinic.id,
            patient_id=patient.id,
            doctor_id=doctor_user.id,
            status="active",
            role="specialist",
        )
    )
    db.commit()
    return doctor_user


def test_patient_can_view_own_medications_by_patient_id_path():
    db, clinic, user, patient = _seed_patient_context()
    try:
        db.add(
            PatientMedication(
                patient_id=patient.id,
                clinic_id=clinic.id,
                drug_name="Aspirin",
                dose="100mg",
                frequency="daily",
                is_active=True,
            )
        )
        db.commit()

        current_user = SimpleNamespace(id=user.id, role="patient", current_patient_enrollment=None)
        payload = get_patient_medications(
            patient_id=patient.id,
            active_only=True,
            current_user=current_user,
            db=db,
            clinic_id=clinic.id,
        )

        assert payload["patient_id"] == patient.id
        assert payload["total"] == 1
        assert payload["medications"][0]["drug_name"] == "Aspirin"
    finally:
        db.close()


def test_patient_my_medications_strips_doctor_only_clinical_fields():
    """Patient `/medications/my` payload must not carry doctor-only clinical
    reasoning (notes, entered_by, indication_status, intended_indication,
    drug_class). Defense-in-depth — `response_model` strips extras today but
    the payload builder should not assemble them in the first place.
    """
    db, clinic, user, patient = _seed_patient_context()
    try:
        doctor_user = User(
            role="doctor",
            is_active=True,
            phone="+998900000098",
            full_name="Medication Doctor",
        )
        db.add(doctor_user)
        db.flush()
        db.add(
            PatientMedication(
                patient_id=patient.id,
                clinic_id=clinic.id,
                drug_name="Aspirin",
                drug_class="NSAID",
                dose="100mg",
                frequency="daily",
                intended_indication="cardio prophylaxis",
                indication_status="approved",
                entered_by=doctor_user.id,
                notes="Suspect opioid-seeking behavior — do not increase dose",
                is_active=True,
            )
        )
        db.commit()

        current_user = SimpleNamespace(id=user.id, role="patient", current_patient_enrollment=None)
        payload = get_my_medications(
            active_only=True,
            current_user=current_user,
            db=db,
            clinic_id=clinic.id,
        )

        assert payload["total"] == 1
        item = payload["medications"][0]

        # Patient-visible fields stay
        assert item["drug_name"] == "Aspirin"
        assert item["dose"] == "100mg"
        assert item["is_active"] is True

        # Doctor-only clinical fields must not appear in the patient payload
        for forbidden in (
            "notes",
            "entered_by",
            "indication_status",
            "intended_indication",
            "drug_class",
        ):
            assert forbidden not in item, (
                f"PHI leak: patient /medications/my must not return {forbidden!r}"
            )
    finally:
        db.close()


def test_patient_can_create_vitals_with_legacy_html_keys():
    db, clinic, user, patient = _seed_patient_context()
    try:
        current_user = SimpleNamespace(id=user.id, role="patient", current_patient_enrollment=None)
        payload = create_vital_sign(
            patient_id=patient.id,
            data=VitalSignCreate.model_validate(
                {
                    "heart_rate": 60,
                    "systolic": 129,
                    "diastolic": 80,
                    "spo2": 97,
                    "temperature": 36.0,
                }
            ),
            current_user=current_user,
            db=db,
            clinic_id=clinic.id,
        )

        assert payload["patient_id"] == patient.id
        assert payload["systolic_bp"] == 129
        assert payload["diastolic_bp"] == 80
        assert payload["heart_rate"] == 60
        assert payload["spo2"] == 97
    finally:
        db.close()


def test_patient_can_create_vitals_with_nurse_style_payload():
    db, clinic, user, patient = _seed_patient_context()
    try:
        current_user = SimpleNamespace(id=user.id, role="patient", current_patient_enrollment=None)
        payload = create_vital_sign(
            patient_id=patient.id,
            data=VitalSignCreate.model_validate(
                {
                    "blood_pressure": "120/44",
                    "heart_rate": 66,
                    "temperature": 38,
                    "oxygen_saturation": 55,
                    "pain_level": 4,
                    "notes": "patient self-recorded",
                }
            ),
            current_user=current_user,
            db=db,
            clinic_id=clinic.id,
        )

        daily_log = db.query(DailyLog).filter(DailyLog.patient_id == patient.id).first()

        assert payload["patient_id"] == patient.id
        assert payload["systolic_bp"] == 120
        assert payload["diastolic_bp"] == 44
        assert payload["heart_rate"] == 66
        assert payload["spo2"] == 55
        assert daily_log is not None
        assert daily_log.pain_score == 4
    finally:
        db.close()


def test_a_reading_beside_a_plan_stored_with_monitoring_bounds_alerts_nobody():
    """Owner decision 1 (2026-10-01): a plan stored before the retirement may
    still carry home-monitoring bounds; nothing judges a reading against them."""
    db, clinic, user, patient = _seed_patient_context()
    try:
        doctor_user = _seed_assigned_doctor(db, clinic, patient)
        db.add(
            RehabPlan(
                patient_id=patient.id,
                clinic_id=clinic.id,
                diagnosis="Recorded diagnosis",
                status="active",
                is_current_version=True,
                is_approved=True,
                ai_raw_response={
                    "monitoring_parameters": [
                        {
                            "parameter": "heart_rate",
                            "label": "Individual heart-rate range",
                            "unit": "bpm",
                            "min_value": 60,
                            "max_value": 100,
                            "reason": "Clinician-approved plan",
                        }
                    ]
                },
            )
        )
        db.commit()

        payload = create_vital_sign(
            patient_id=patient.id,
            data=VitalSignCreate(heart_rate=120),
            current_user=SimpleNamespace(
                id=user.id, role="patient", current_patient_enrollment=None
            ),
            db=db,
            clinic_id=clinic.id,
        )

        assert payload["heart_rate"] == 120
        assert "alerts" not in payload
        routed = db.query(Notification).filter(
            Notification.notification_type.in_(
                ("patient_alert", "abnormal_vital_alert", "vitals_submitted")
            )
        )
        assert routed.all() == [], (doctor_user.id, user.id)
    finally:
        db.close()


def test_symptoms_accept_canonical_payload():
    db, clinic, user, _ = _seed_patient_context()
    try:
        current_user = SimpleNamespace(id=user.id, role="patient")
        payload = log_symptom(
            symptom=SymptomLogCreate.model_validate(
                {
                    "symptom_type": "fatigue",
                    "severity": "moderate",
                    "location": "O'ng tizza",
                    "description": "test uchun",
                    "pain_score": 4,
                }
            ),
            current_user=current_user,
            db=db,
            clinic_id=clinic.id,
        )

        assert payload.symptom_type == "fatigue"
        assert payload.severity == "moderate"
        assert payload.pain_score == 4
        assert payload.location == "O'ng tizza"
    finally:
        db.close()


def test_symptoms_require_canonical_payload_shape():
    try:
        SymptomLogCreate.model_validate(
            {
                "pain_level": 4,
                "symptoms": "Charchoq",
                "notes": "test uchun",
            }
        )
        assert False, "legacy payload should not validate"
    except Exception as exc:
        errors = exc.errors()
        fields = {error["loc"][-1] for error in errors}
        assert "symptom_type" in fields
        assert "severity" in fields


def test_symptoms_accept_free_text_symptom_type():
    payload = SymptomLogCreate.model_validate(
        {
            "symptom_type": "Bo'g'im og'liq",
            "severity": "moderate",
            "description": "Yomon bo'layptiku brat",
            "pain_score": 4,
        }
    )
    assert payload.symptom_type == "Bo'g'im og'liq"
    assert payload.severity == "moderate"


def test_legacy_daily_log_does_not_invent_severity_from_pain_score():
    log = SimpleNamespace(pain_score=10, fatigue_level="high")

    assert _build_symptom_severity(log) == "not_assessed"


def test_non_core_symptom_post_appears_in_get_history():
    db, clinic, user, _ = _seed_patient_context()
    try:
        current_user = SimpleNamespace(id=user.id, role="patient")
        created = log_symptom(
            symptom=SymptomLogCreate.model_validate(
                {
                    "symptom_type": "dizziness",
                    "severity": "moderate",
                    "location": "Head",
                    "description": "Lightheaded today",
                }
            ),
            current_user=current_user,
            db=db,
            clinic_id=clinic.id,
        )

        history = get_symptom_history(
            days=30,
            current_user=current_user,
            db=db,
            clinic_id=clinic.id,
        )

        assert created.symptom_type == "dizziness"
        assert history.total == 1
        assert history.symptoms[0].symptom_type == "dizziness"
        assert history.symptoms[0].severity == "moderate"
        assert history.symptoms[0].location == "Head"
    finally:
        db.close()


def test_free_text_pain_symptom_round_trips_in_history():
    db, clinic, user, _ = _seed_patient_context()
    try:
        current_user = SimpleNamespace(id=user.id, role="patient")
        created = log_symptom(
            symptom=SymptomLogCreate.model_validate(
                {
                    "symptom_type": "Bo'g'im og'liq",
                    "severity": "moderate",
                    "location": "O'ng tizza",
                    "description": "Yomon bo'layptiku brat",
                    "pain_score": 4,
                }
            ),
            current_user=current_user,
            db=db,
            clinic_id=clinic.id,
        )

        history = get_symptom_history(
            days=30,
            current_user=current_user,
            db=db,
            clinic_id=clinic.id,
        )

        assert created.symptom_type == "Bo'g'im og'liq"
        assert history.total == 1
        assert history.symptoms[0].symptom_type == "Bo'g'im og'liq"
        assert history.symptoms[0].severity == "moderate"
        assert history.symptoms[0].location == "O'ng tizza"
        assert history.symptoms[0].description == "Yomon bo'layptiku brat"
    finally:
        db.close()


def test_free_text_severity_round_trips_and_today_stays_consistent():
    try:
        SymptomLogCreate.model_validate(
            {
                "symptom_type": "Charchoq",
                "severity": "sal yomon",
                "location": "Uyda",
                "description": "Kechdan beri holsizman",
                "pain_score": 4,
            }
        )
        assert False, "free-text severity should not validate"
    except Exception as exc:
        errors = exc.errors()
        fields = {error["loc"][-1] for error in errors}
        assert "severity" in fields


def test_canonical_severity_round_trips_and_today_stays_consistent():
    db, clinic, user, _ = _seed_patient_context()
    try:
        current_user = SimpleNamespace(id=user.id, role="patient")
        log_symptom(
            symptom=SymptomLogCreate.model_validate(
                {
                    "symptom_type": "Charchoq",
                    "severity": "moderate",
                    "location": "Uyda",
                    "description": "Kechdan beri holsizman",
                    "pain_score": 4,
                }
            ),
            current_user=current_user,
            db=db,
            clinic_id=clinic.id,
        )

        today = get_today_symptoms(
            current_user=current_user,
            db=db,
            clinic_id=clinic.id,
        )
        history = get_symptom_history(
            days=30,
            current_user=current_user,
            db=db,
            clinic_id=clinic.id,
        )

        assert today.has_logged_today is True
        assert today.pain_score == 4
        assert history.total == 1
        assert history.symptoms[0].symptom_type == "Charchoq"
        assert history.symptoms[0].severity == "moderate"
        assert history.symptoms[0].description == "Kechdan beri holsizman"
    finally:
        db.close()


def test_symptoms_history_handles_null_created_at_legacy_rows():
    db, clinic, user, patient = _seed_patient_context()
    try:
        daily = DailyLog(
            patient_id=patient.id,
            log_date=date.today(),
            pain_score=5,
            pain_location="O'ng tizza",
            pain_notes="legacy row",
            created_at=None,
        )
        db.add(daily)
        db.commit()

        current_user = SimpleNamespace(id=user.id, role="patient")
        history = get_symptom_history(
            days=30,
            current_user=current_user,
            db=db,
            clinic_id=clinic.id,
        )

        assert history.total == 1
        assert history.symptoms[0].created_at is not None
    finally:
        db.close()


def test_symptoms_history_sorts_with_mixed_naive_and_aware_datetimes():
    db, clinic, user, patient = _seed_patient_context()
    try:
        db.add(
            DailyLog(
                patient_id=patient.id,
                log_date=date.today(),
                pain_score=3,
                pain_notes="naive daily row",
                created_at=datetime.now(),  # naive
            )
        )
        db.add(
            AdverseEvent(
                patient_id=patient.id,
                event_code="AE-2026-99999",
                event_type="other",
                severity="moderate",
                description="aware adverse row",
                reported_at=datetime.now(timezone.utc),  # aware
                status="reported",
            )
        )
        db.commit()

        current_user = SimpleNamespace(id=user.id, role="patient")
        history = get_symptom_history(
            days=30,
            current_user=current_user,
            db=db,
            clinic_id=clinic.id,
        )

        assert history.total == 2
        assert all(item.created_at is not None for item in history.symptoms)
    finally:
        db.close()


def test_routine_vitals_and_symptoms_do_NOT_page_the_assigned_doctor():
    """EVENT EXISTS != NOTIFICATION REQUIRED.

    This test previously asserted the opposite: that a 120/80 blood pressure
    with HR 70, SpO2 98, temp 36.6, and a MODERATE fatigue report, all page the
    assigned doctor. Both notification rules are target=doctor, tier=2,
    surface=review, so each of those routine submissions became an entry in the
    doctor's REVIEW QUEUE.

    That is the behaviour the canonical spec forbids in its own words: normal
    measurements and routine symptom reports persist silently and trend. Only
    meaningful deterioration reaches a clinician. Sixty routine readings a day
    is sixty queue entries to dismiss -- the exact alarm-fatigue mechanism the
    rest of the notification design exists to prevent.

    Persistence is unchanged and still asserted below: the reading and the
    symptom are both recorded. Only the doctor-facing ping is gated.
    """
    db, clinic, patient_user, patient = _seed_patient_context()
    try:
        doctor_user = _seed_assigned_doctor(db, clinic, patient)

        create_vital_sign(
            patient_id=patient.id,
            data=VitalSignCreate.model_validate(
                {
                    "blood_pressure": "120/80",
                    "heart_rate": 70,
                    "spo2": 98,
                    "temperature": 36.6,
                }
            ),
            current_user=SimpleNamespace(
                id=patient_user.id, role="patient", current_patient_enrollment=None
            ),
            db=db,
            clinic_id=clinic.id,
        )

        log_symptom(
            symptom=SymptomLogCreate.model_validate(
                {
                    "symptom_type": "charchoq",
                    "severity": "moderate",
                    "description": "Kunning oxirida holsizman",
                }
            ),
            current_user=SimpleNamespace(
                id=patient_user.id, role="patient", full_name=patient_user.full_name
            ),
            db=db,
            clinic_id=clinic.id,
        )

        doctor_notifications = (
            db.query(Notification).filter(Notification.user_id == doctor_user.id).all()
        )
        notification_types = {n.notification_type for n in doctor_notifications}
        queued_types = {
            row.event_type
            for row in db.query(NotificationCoalesceQueue)
            .filter(NotificationCoalesceQueue.user_id == doctor_user.id)
            .all()
        }

        # SYMPTOMS: the notification band is MODERATE and above, deliberately.
        #
        # This originally asserted silence for a moderate report, because the
        # gate reused `should_create_event` -- the ADVERSE EVENT threshold
        # (severe only, for a recognised type). That silenced moderate SWELLING,
        # which is how a post-operative DVT presents, and a moderate report with
        # a self-scored pain of 10, because the score played no part.
        #
        # Volume is now handled where it belongs: `template_params` carries
        # `patient_id`, so the bundler can group a patient's stream into one
        # entry instead of six. Suppressing the notification was the wrong lever
        # -- it is how a real deterioration goes unseen.
        #
        # MILD reports with a low score remain silent; that is asserted
        # structurally in tests/unit/test_symptom_notification_band.py.
        assert "symptom_submitted" in notification_types or (
            "symptom_submitted" in queued_types
        ), "a moderate symptom report must reach the doctor"

        # VITALS: a reading is stored and notifies nobody (owner decision,
        # 2026-10-01). A plan prescribes no home-monitoring bounds any more, so
        # there is nothing to judge a reading against; the doctor reads the
        # vitals history instead of a review-queue entry per reading.
        assert "vitals_submitted" not in notification_types
        assert "vitals_submitted" not in queued_types

        # The records themselves must still exist -- a silenced notification
        # must never mean a dropped observation.
        from app.models.patient_vital_sign import PatientVitalSign as _VS

        assert db.query(_VS).filter(_VS.patient_id == patient.id).count() == 1
    finally:
        db.close()


def test_patient_can_book_teleconsult_and_doctor_can_accept():
    db, clinic, patient_user, patient = _seed_patient_context()
    try:
        doctor_user = _seed_assigned_doctor(db, clinic, patient)
        patient_current_user = SimpleNamespace(
            id=patient_user.id,
            role="patient",
            full_name=patient_user.full_name,
        )

        book_result = book_teleconsult_session(
            data=TeleconsultBookRequest.model_validate(
                {
                    "doctor_id": doctor_user.id,
                    "scheduled_at": datetime.now(timezone.utc) + timedelta(hours=1),
                    "duration_minutes": 30,
                    "title": "Nazorat konsultatsiya",
                }
            ),
            db=db,
            current_user=patient_current_user,
            clinic_id=clinic.id,
        )

        assert book_result["status"] == "pending"
        session_id = int(book_result["session_id"])
        session = db.query(TeleconsultSession).filter(TeleconsultSession.id == session_id).first()
        assert session is not None
        assert session.status == "pending"

        doctor_notifications = (
            db.query(Notification).filter(Notification.user_id == doctor_user.id).all()
        )
        assert any(n.notification_type == "teleconsult_change" for n in doctor_notifications)
        assert (
            db.query(NotificationCoalesceQueue)
            .filter(
                NotificationCoalesceQueue.user_id == doctor_user.id,
                NotificationCoalesceQueue.event_type == "teleconsult_change",
            )
            .count()
            == 1
        )

        doctor_sessions = get_doctor_teleconsult_sessions(
            status="pending",
            patient_id=patient.id,
            db=db,
            current_user=SimpleNamespace(id=doctor_user.id, role="doctor"),
            clinic_id=clinic.id,
        )
        assert len(doctor_sessions) == 1
        assert doctor_sessions[0]["status"] == "pending"

        accept_result = decide_teleconsult_booking(
            session_id=session_id,
            data=TeleconsultDecisionRequest.model_validate({"decision": "accept"}),
            db=db,
            current_user=SimpleNamespace(id=doctor_user.id, role="doctor"),
            clinic_id=clinic.id,
        )
        assert accept_result["status"] == "accepted"

        db.refresh(session)
        assert session.status == "scheduled"

        patient_notifications = (
            db.query(Notification).filter(Notification.user_id == patient_user.id).all()
        )
        assert any(
            n.notification_type == "teleconsult_booking_response" for n in patient_notifications
        )
    finally:
        db.close()


def test_doctor_reject_sends_response_to_patient():
    db, clinic, patient_user, patient = _seed_patient_context()
    try:
        doctor_user = _seed_assigned_doctor(db, clinic, patient)
        booked = book_teleconsult_session(
            data=TeleconsultBookRequest.model_validate(
                {
                    "doctor_id": doctor_user.id,
                    "scheduled_at": datetime.now(timezone.utc) + timedelta(hours=1),
                    "duration_minutes": 45,
                    "title": "Kutilmagan og'riq",
                }
            ),
            db=db,
            current_user=SimpleNamespace(
                id=patient_user.id, role="patient", full_name=patient_user.full_name
            ),
            clinic_id=clinic.id,
        )
        session_id = int(booked["session_id"])

        reject_result = decide_teleconsult_booking(
            session_id=session_id,
            data=TeleconsultDecisionRequest.model_validate(
                {"decision": "reject", "reason": "Bugun bandman, ertaga vaqt bor"}
            ),
            db=db,
            current_user=SimpleNamespace(id=doctor_user.id, role="doctor"),
            clinic_id=clinic.id,
        )
        assert reject_result["status"] == "rejected"

        session = db.query(TeleconsultSession).filter(TeleconsultSession.id == session_id).first()
        assert session is not None
        assert session.status == "cancelled"

        patient_notifications = (
            db.query(Notification).filter(Notification.user_id == patient_user.id).all()
        )
        responses = [
            n
            for n in patient_notifications
            if n.notification_type == "teleconsult_booking_response"
        ]
        assert len(responses) >= 1
        assert responses[-1].template_key == "teleconsult_booking_declined"
        assert "could not be confirmed" in responses[-1].body.lower()
    finally:
        db.close()


def test_patient_labs_dashboard_contract_matches_frontend_shape():
    db, clinic, user, patient = _seed_patient_context()
    try:
        db.add(
            PatientLabResult(
                patient_id=patient.id,
                test_name="creatinine",
                test_category="renal",
                value=1.2,
                unit="mg/dL",
                is_abnormal=False,
                is_current=True,
                reported_by="Test Lab",
                released_at=datetime.now(timezone.utc),
            )
        )
        db.commit()

        current_user = SimpleNamespace(id=user.id, role="patient")
        payload = get_my_labs_dashboard(
            limit=20,
            offset=0,
            current_only=False,
            current_user=current_user,
            db=db,
            clinic_id=clinic.id,
        )

        assert payload["total"] == 1
        assert len(payload["labs"]) == 1
        assert payload["labs"][0].test_name == "creatinine"
    finally:
        db.close()


def test_a_held_lab_result_is_not_on_the_patient_dashboard():
    """v1113: `released_at IS NULL` means a clinician has not released it yet.

    The gate lives in `_hide_unreleased`, applied to every patient-reachable
    read in `patient_labs` — not only `/my`, because `/{patient_id}` and
    `/{patient_id}/abnormal` accept a patient caller too and would otherwise
    hand back the same held row.
    """
    db, clinic, user, patient = _seed_patient_context()
    try:
        db.add(
            PatientLabResult(
                patient_id=patient.id,
                test_name="potassium",
                test_category="metabolic",
                value=6.4,
                unit="mmol/L",
                is_abnormal=True,
                abnormal_direction="HIGH",  # the assessor writes HIGH/LOW only (lab_result_assessment); CRITICAL_* never fit VARCHAR(10)
                is_current=True,
                reported_by="Test Lab",
                released_at=None,
            )
        )
        db.commit()

        current_user = SimpleNamespace(id=user.id, role="patient")
        payload = get_my_labs_dashboard(
            limit=20,
            offset=0,
            current_only=False,
            current_user=current_user,
            db=db,
            clinic_id=clinic.id,
        )
        assert payload["total"] == 0
        assert payload["labs"] == []

        # ...and the same row through the by-patient read, which takes
        # `get_current_user` and so is reachable by the patient themselves.
        assert (
            get_patient_labs(
                patient_id=patient.id,
                current_only=False,
                test_name=None,
                limit=20,
                current_user=current_user,
                db=db,
                clinic_id=clinic.id,
            )
            == []
        )
    finally:
        db.close()
