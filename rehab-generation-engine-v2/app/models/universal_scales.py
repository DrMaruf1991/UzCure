"""
Universal Clinical Scales for UzCure
Supports: Orthopedic, Neurological, Cardiac, Pulmonary, Geriatric patients
"""

from sqlalchemy import Column, Integer, Float, String, Boolean, JSON, ForeignKey, DateTime, Numeric
from app.db.database import Base
from datetime import datetime, timezone


class UniversalAssessment(Base):
    """Master assessment containing all universal scales"""

    __tablename__ = "universal_assessments"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False)
    # Tenancy denormalization (migration v947_tenancy_denorm_batch3): clinic_id
    # for direct clinic-scoped filtering. nullable=True to match the migration
    # (NOT NULL deferred until backfill). Added so the ORM model the test harness
    # builds via create_all matches the real (migration-built) schema.
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=True, index=True
    )
    assessed_by = Column(Integer, ForeignKey("users.id"))
    assessment_date = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    assessment_type = Column(String(50))  # initial, progress, discharge

    # ==========================================
    # PAIN SCALES (Universal)
    # ==========================================
    vas_pain = Column(Integer)  # 0-100 mm Visual Analog Scale
    nprs_pain = Column(Integer)  # 0-10 Numeric Pain Rating
    pain_location = Column(JSON)  # {"areas": ["lower_back", "knee_right"], "primary": "lower_back"}
    pain_type = Column(String(50))  # sharp, dull, burning, aching
    pain_frequency = Column(String(50))  # constant, intermittent, occasional
    pain_aggravating = Column(JSON)  # ["walking", "sitting", "bending"]
    pain_relieving = Column(JSON)  # ["rest", "medication", "ice"]

    # ==========================================
    # FUNCTIONAL MOBILITY (Universal)
    # ==========================================
    timed_up_and_go = Column(Numeric(5, 2))  # seconds - TUG test
    five_times_sit_to_stand = Column(Numeric(5, 2))  # seconds - 5xSTS
    six_min_walk_distance = Column(Integer)  # meters - 6MWT
    six_min_walk_spo2_start = Column(Integer)
    six_min_walk_spo2_end = Column(Integer)
    six_min_walk_hr_start = Column(Integer)
    six_min_walk_hr_end = Column(Integer)
    six_min_walk_borg_end = Column(Integer)
    ten_meter_walk_time = Column(Numeric(5, 2))  # seconds
    ten_meter_walk_speed = Column(Numeric(4, 3))  # m/s (calculated)
    gait_aid_used = Column(String(50))  # none, cane, walker, wheelchair

    # ==========================================
    # STRENGTH (Universal)
    # ==========================================
    grip_strength_right = Column(Float)  # kg
    grip_strength_left = Column(Float)  # kg
    manual_muscle_test = Column(JSON)  # {"hip_flexion_R": 4, "knee_ext_L": 3, ...}

    # ==========================================
    # BALANCE (Universal)
    # ==========================================
    berg_balance_scale = Column(Integer)  # 0-56
    single_leg_stance_right = Column(Float)  # seconds
    single_leg_stance_left = Column(Float)  # seconds
    tandem_stance = Column(Float)  # seconds
    romberg_test = Column(String(20))  # positive, negative

    # ==========================================
    # RANGE OF MOTION (Orthopedic)
    # ==========================================
    rom_data = Column(JSON)  # {"shoulder_flex_R": 160, "knee_flex_L": 110, ...}

    # ==========================================
    # MENTAL HEALTH (Universal)
    # ==========================================
    phq9_score = Column(Integer)  # 0-27 depression
    gad7_score = Column(Integer)  # 0-21 anxiety
    fatigue_severity_scale = Column(Integer)  # 9-63
    pain_catastrophizing = Column(Integer)  # 0-52 PCS

    # ==========================================
    # COGNITION (Neurological/Geriatric)
    # ==========================================
    mmse_score = Column(Integer)  # 0-30
    moca_score = Column(Integer)  # 0-30

    # ==========================================
    # ADL FUNCTION (Universal)
    # ==========================================
    barthel_index = Column(Integer)  # 0-100 (already have)
    katz_adl = Column(Integer)  # 0-6 basic ADL
    lawton_iadl = Column(Integer)  # 0-8 instrumental ADL

    # ==========================================
    # CONDITION-SPECIFIC: ORTHOPEDIC
    # ==========================================
    oswestry_score = Column(Integer)  # 0-100 low back
    neck_disability_index = Column(Integer)  # 0-100 cervical
    quick_dash_score = Column(Float)  # 0-100 upper extremity
    womac_pain = Column(Integer)  # 0-20
    womac_stiffness = Column(Integer)  # 0-8
    womac_function = Column(Integer)  # 0-68
    womac_total = Column(Integer)  # 0-96
    koos_pain = Column(Integer)  # 0-100 (100=best)
    koos_symptoms = Column(Integer)
    koos_adl = Column(Integer)
    koos_sport = Column(Integer)
    koos_qol = Column(Integer)
    hoos_pain = Column(Integer)  # 0-100 (100=best)
    hoos_symptoms = Column(Integer)
    hoos_adl = Column(Integer)
    hoos_sport = Column(Integer)
    hoos_qol = Column(Integer)

    # ==========================================
    # CONDITION-SPECIFIC: NEUROLOGICAL
    # ==========================================
    modified_rankin_scale = Column(Integer)  # 0-6 (already have)
    modified_ashworth_scale = Column(JSON)  # per limb (already have)
    fugl_meyer_upper = Column(Integer)  # 0-66
    fugl_meyer_lower = Column(Integer)  # 0-34
    fugl_meyer_total = Column(Integer)  # 0-226
    nihss_score = Column(Integer)  # 0-42 stroke severity
    asia_motor_score = Column(Integer)  # 0-100 spinal cord
    asia_sensory_score = Column(Integer)
    asia_impairment_scale = Column(String(1))  # A, B, C, D, E

    # ==========================================
    # CONDITION-SPECIFIC: CARDIAC
    # ==========================================
    nyha_class = Column(String(5))  # I, II, III, IV (already have)
    borg_rpe = Column(Integer)  # 6-20 Rate of Perceived Exertion
    borg_dyspnea = Column(Integer)  # 0-10 (already have)
    mets_capacity = Column(Float)  # estimated METs
    ejection_fraction = Column(Integer)  # % if known

    # ==========================================
    # CONDITION-SPECIFIC: PULMONARY
    # ==========================================
    mmrc_dyspnea = Column(Integer)  # 0-4
    cat_score = Column(Integer)  # 0-40 COPD Assessment Test
    fev1_percent = Column(Integer)  # % predicted
    fvc_percent = Column(Integer)  # % predicted

    # ==========================================
    # CONDITION-SPECIFIC: GERIATRIC
    # ==========================================
    frailty_index = Column(Float)  # 0-1
    sarc_f_score = Column(Integer)  # 0-10 sarcopenia
    mna_score = Column(Float)  # 0-30 nutrition
    falls_last_year = Column(Integer)
    fear_of_falling = Column(Integer)  # 0-10

    # ==========================================
    # QUALITY OF LIFE (Universal)
    # ==========================================
    eq5d_mobility = Column(Integer)  # 1-5
    eq5d_self_care = Column(Integer)  # 1-5
    eq5d_usual_activities = Column(Integer)  # 1-5
    eq5d_pain_discomfort = Column(Integer)  # 1-5
    eq5d_anxiety_depression = Column(Integer)  # 1-5
    eq5d_vas = Column(Integer)  # 0-100 overall health
    sf36_pcs = Column(Float)  # Physical Component Score
    sf36_mcs = Column(Float)  # Mental Component Score

    # ==========================================
    # PATIENT-REPORTED OUTCOMES
    # ==========================================
    global_rating_of_change = Column(Integer)  # -7 to +7
    patient_satisfaction = Column(Integer)  # 0-10
    treatment_goals_met = Column(Integer)  # 0-100%

    # ==========================================
    # SAFETY FLAGS
    # ==========================================
    fall_risk_level = Column(String(20))  # low, moderate, high
    cardiac_risk_level = Column(String(20))
    cognitive_impairment = Column(Boolean)
    requires_supervision = Column(Boolean)

    # Metadata
    notes = Column(String(2000))
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
