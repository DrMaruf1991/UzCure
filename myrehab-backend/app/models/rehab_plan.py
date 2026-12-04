"""
RehabPlan Model (Enhanced with Version Control + Governance + Pipeline Status)
===============================================================================
Evidence-based rehabilitation plan with:
- Version tracking (v1.0 -> v1.1 -> v2.0)
- Approval workflow
- Red flags persistence
- Clinical interpretation storage
- Protocol governance
- Pipeline status lifecycle: DRAFT -> VALIDATED -> APPROVED -> DELIVERED -> EXPIRED
"""

from datetime import datetime, timezone  # P1-4b: timezone was missing
from sqlalchemy import (
    Column,
    Integer,
    String,
    ForeignKey,
    DateTime,
    Boolean,
    Text,
    Float,
    JSON,
    Index,
    CheckConstraint,
)
from sqlalchemy.orm import relationship, validates
from sqlalchemy.sql import func

from app.db.database import Base
from app.core.encryption import EncryptedString, EncryptedText, blind_index_field
from app.domain.plan.lifecycle import PlanStatus, RiskLevel, SafetyVerdict

# The reasons a patient may give for pausing their own plan. A stable code, never
# prose: clients name it in the reader's language.
PATIENT_PAUSE_REASONS = (
    "pain_flare",
    "work",
    "travel",
    "fatigue",
    "family",
    "mood",
    "medical",
    "other",
)


# Canonical lifecycle states — defined in app.domain.plan.lifecycle. Kept here
# as a flat list for legacy callers that import VALID_PLAN_STATUSES.
VALID_PLAN_STATUSES = [s.value for s in PlanStatus]


class RehabPlan(Base):
    __tablename__ = "rehab_plans"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'validated', 'approved', 'delivered', 'active', "
            "'paused', 'completed', 'expired', 'rejected', 'blocked')",
            name="ck_rehab_plans_status_canonical",
        ),
        CheckConstraint(
            "safety_verdict IS NULL OR safety_verdict IN ('OK', 'RESTRICT', 'HARD_RESTRICT')",
            name="ck_rehab_plans_safety_verdict_canonical",
        ),
        Index(
            "ix_rehab_plans_patient_clinic_current_status",
            "patient_id",
            "clinic_id",
            "is_current_version",
            "status",
        ),
        Index(
            "ix_rehab_plans_patient_clinic_current_approved_status",
            "patient_id",
            "clinic_id",
            "is_current_version",
            "is_approved",
            "status",
        ),
        Index(
            "ix_rehab_plans_doctor_status_created_at",
            "doctor_id",
            "status",
            "created_at",
        ),
        Index(
            "ix_rehab_plans_patient_status_current_created_at",
            "patient_id",
            "status",
            "is_current_version",
            "created_at",
        ),
        {"extend_existing": True},
    )

    id = Column(Integer, primary_key=True, index=True)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=True, index=True)

    # ===== VERSION CONTROL =====
    version_number = Column(Float, default=1.0, nullable=False)
    parent_plan_id = Column(Integer, ForeignKey("rehab_plans.id"), nullable=True)
    # server_default (v1136) as well as the Python default: the Python one only
    # applies to writers that go through the ORM, so anything else — a raw
    # INSERT omitting the column, an import, a repair script — landed NULL.
    # `bool(None)` is false, and the patient-facing read then called such a plan
    # a replaced version and refused to let the patient start it (FLOW-012 B3).
    is_current_version = Column(Boolean, default=True, server_default="true", index=True)

    # ===== APPROVAL WORKFLOW =====
    is_approved = Column(Boolean, default=False, index=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    approved_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    approval_checklist = Column(JSON, nullable=True)

    # ===== PROTOCOL GOVERNANCE =====
    protocol_template_id = Column(String(100), nullable=True)
    protocol_version = Column(String(20), nullable=True)
    governance_approved_by = Column(String(200), nullable=True)
    governance_approval_date = Column(DateTime(timezone=True), nullable=True)
    governance_review_due = Column(DateTime(timezone=True), nullable=True)
    governance_safety_alerts = Column(JSON, nullable=True)

    # ===== LINKS =====
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    doctor_id = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # ===== DIAGNOSIS =====
    diagnosis = Column(EncryptedText, nullable=False)
    diagnosis_hash = Column(String(67), nullable=False, index=True)
    diagnosis_icd_code = Column(EncryptedString(512), nullable=True)
    diagnosis_stage = Column(EncryptedString(512), nullable=True)

    # Plan text (legacy)
    plan_text = Column(Text, nullable=True)

    # ===== DYNAMIC DURATION =====
    duration_weeks = Column(Integer, nullable=True)
    duration_days = Column(Integer, nullable=True)
    duration_rationale = Column(Text, nullable=True)

    # ===== PHASE TRACKING =====
    total_phases = Column(Integer, default=3)
    current_phase_number = Column(Integer, default=1)

    # ===== STATUS (lifecycle) =====
    status = Column(String(30), default="draft", index=True)
    # Valid: draft, validated, approved, delivered, active, paused, completed,
    # expired, rejected, blocked.

    # ===== PIPELINE METADATA (v9.0) =====
    safety_verdict = Column(String(20), nullable=True)  # OK, RESTRICT, HARD_RESTRICT
    risk_level = Column(String(30), nullable=True)  # no_risk, low_risk, moderate_risk, high_risk
    supervision_level = Column(String(30), nullable=True)  # self, remote, in_person
    firewall_passed = Column(Boolean, nullable=True)  # True/False
    render_mode = Column(String(30), nullable=True)  # AI_COMPOSED, TEMPLATE_RENDERED, BLOCKED
    is_fallback = Column(
        Boolean, nullable=True, default=False
    )  # P2-2 FIX: v705 migration adds column but ORM was missing
    engine_version = Column(String(20), nullable=True)  # e.g. "9.0.0"
    plan_hash = Column(String(64), nullable=True)  # SHA-256
    prompt_hash = Column(String(64), nullable=True)  # SHA-256

    # ===== PATIENT BASELINE =====
    baseline_mobility = Column(String(200), nullable=True)
    baseline_pain_score = Column(Integer, nullable=True)
    baseline_adl_score = Column(String(100), nullable=True)
    baseline_endurance = Column(String(200), nullable=True)

    # ===== RISK FACTORS =====
    fall_risk = Column(Boolean, default=False)
    osteoporosis_risk = Column(Boolean, default=False)
    frailty_risk = Column(Boolean, default=False)
    bleeding_risk = Column(Boolean, default=False)

    # ===== RESTRICTIONS =====
    weight_bearing_status = Column(String(100), nullable=True)
    rom_restrictions = Column(Text, nullable=True)
    activity_precautions = Column(Text, nullable=True)

    # ===== RED FLAGS & STOP CRITERIA =====
    red_flags = Column(JSON, nullable=True)
    # Legacy: the plan-level stop criteria and emergency action were retired on
    # 2026-10-01. No web-API writer remains; the columns stay (the mobile
    # deployment shares this database; no migration).
    stop_criteria = Column(JSON, nullable=True)
    emergency_protocol = Column(Text, nullable=True)

    # ===== CLINICAL INTERPRETATION (Doctor Only) =====
    clinical_interpretation = Column(JSON, nullable=True)

    # ===== EVIDENCE & GUIDELINES =====
    evidence_sources = Column(Text, nullable=True)
    guideline_references = Column(JSON, nullable=True)
    output_language = Column(String(10), default="en", nullable=False)  # ISO: en, ru, uz, en-gb
    ai_provider = Column(String(50), nullable=True)
    ai_confidence_level = Column(String(50), nullable=True)
    ai_raw_response = Column(JSON, nullable=True)

    # ===== GOALS =====
    short_term_goals = Column(Text, nullable=True)
    long_term_goals = Column(Text, nullable=True)

    # ===== TIMESTAMPS =====
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    activated_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    validated_at = Column(DateTime(timezone=True), nullable=True)
    delivered_at = Column(DateTime(timezone=True), nullable=True)

    # ===== START DATE MANAGEMENT =====
    planned_start_date = Column(DateTime(timezone=True), nullable=True)
    actual_start_date = Column(DateTime(timezone=True), nullable=True)
    earliest_start_days = Column(Integer, default=0)  # Doctor config: min days after discharge
    latest_start_days = Column(Integer, default=14)  # Doctor config: max days allowed to delay
    patient_can_self_delay = Column(Boolean, default=True)  # Can patient delay without approval?
    delay_approval_threshold_days = Column(
        Integer, default=7
    )  # After X days delay â†’ auto-alert doctor
    auto_alert_sent = Column(Boolean, default=False)  # Track if delay alert was sent

    # ===== DELAY TRACKING =====
    delay_reason = Column(
        String(50), nullable=True
    )  # work, travel, pain_flare, fatigue, family, mood, other
    delay_notes = Column(Text, nullable=True)
    delay_count = Column(Integer, default=0)  # How many times patient delayed

    # ===== RAMP-UP START =====
    ramp_up_enabled = Column(Boolean, default=False)  # Soft start option
    ramp_up_days = Column(Integer, default=3)  # Days of reduced intensity

    # ===== PAUSE & RESUME =====
    is_paused = Column(Boolean, default=False)
    paused_at = Column(DateTime(timezone=True), nullable=True)
    pause_reason = Column(String(50), nullable=True)
    pause_notes = Column(Text, nullable=True)
    pause_count = Column(Integer, default=0)
    total_pause_days = Column(Integer, default=0)
    max_pause_days = Column(Integer, default=3)  # Doctor config: max consecutive pause days

    # ===== READINESS CHECK (retired 2026-10-01) =====
    # The readiness review is removed: nothing in the web API writes or reads
    # these columns. They stay because the mobile deployment shares this
    # database (no migration).
    readiness_check_completed = Column(Boolean, default=False)
    readiness_check_passed = Column(Boolean, nullable=True)
    readiness_check_data = Column(JSON, nullable=True)  # Stores questionnaire answers
    readiness_check_at = Column(DateTime(timezone=True), nullable=True)

    # ===== SCHEDULE SHIFT TRACKING =====
    original_start_date = Column(DateTime(timezone=True), nullable=True)
    schedule_shift_days = Column(Integer, default=0)  # Total days shifted from original

    # ===== RELATIONSHIPS =====
    parent_plan = relationship("RehabPlan", remote_side=[id], backref="child_versions")

    # ========================================================================
    # CANONICAL VALUE VALIDATORS
    # ========================================================================
    # SQLAlchemy boundary guard: coerce legacy synonyms and reject unknown
    # values before the row hits Postgres (where the CHECK constraint from
    # v984 would otherwise raise a less helpful error).

    @validates("status")
    def _validate_status(self, key, value):  # noqa: D401, ARG002
        if value is None:
            return value
        try:
            canonical = PlanStatus(value).value
        except ValueError as exc:
            raise ValueError(f"Invalid plan status: {value!r}") from exc
        # Keep duplicate bool flags in sync — raw status assignment used to
        # leave `is_approved` / `is_paused` stale; transition_to() did this
        # by hand. Centralising in the validator catches every code path.
        if canonical == PlanStatus.APPROVED.value:
            self.is_approved = True
        elif canonical == PlanStatus.REJECTED.value:
            self.is_approved = False
        if canonical == PlanStatus.PAUSED.value:
            self.is_paused = True
        elif canonical == PlanStatus.ACTIVE.value:
            self.is_paused = False
            # The pause is over, so its reason no longer describes the plan: a later
            # pause (a clinician's) must never inherit the patient's earlier code.
            self.pause_reason = None
        return canonical

    @validates("diagnosis")
    def _sync_diagnosis_blind_index(self, key, value):  # noqa: ARG002
        if value is None:
            self.diagnosis_hash = None
            return value
        if not value.strip():
            raise ValueError("diagnosis must not be blank")
        self.diagnosis_hash = blind_index_field(value, context="rehab_plans.diagnosis")
        return value

    @validates("safety_verdict")
    def _validate_safety_verdict(self, key, value):  # noqa: D401, ARG002
        if value is None or value == "":
            return value
        try:
            return SafetyVerdict(value).value
        except ValueError as exc:
            raise ValueError(f"Invalid safety_verdict: {value!r}") from exc

    @validates("risk_level")
    def _validate_risk_level(self, key, value):  # noqa: D401, ARG002
        if value is None or value == "":
            return value
        try:
            return RiskLevel(value).value
        except ValueError as exc:
            raise ValueError(f"Invalid risk_level: {value!r}") from exc

    # ========================================================================
    # LIFECYCLE TRANSITIONS
    # ========================================================================

    def transition_to(self, new_status: str, actor_id: int = None) -> bool:
        """
        Transition plan to new status with validation.

        Valid transitions:
            draft -> validated (by pipeline)
            draft -> blocked (by safety gate)
            validated -> approved (by doctor)
            validated -> rejected (by doctor)
            approved -> delivered (by system)
            delivered -> active (by system when patient starts)
            active -> completed (by system when duration ends)
            any -> expired (by system)
        """
        # Canonical 10-state transition map (see app.domain.plan.lifecycle.TRANSITIONS).
        VALID_TRANSITIONS = {
            "draft": ["validated", "rejected", "blocked"],
            "validated": ["approved", "rejected", "blocked"],
            "approved": ["delivered", "expired"],
            "delivered": ["active", "expired"],
            "active": ["paused", "completed", "expired"],
            "paused": ["active", "expired"],
            "rejected": ["draft"],
            "completed": ["expired"],
            "blocked": [],
            "expired": [],
        }

        allowed = VALID_TRANSITIONS.get(self.status, [])
        if new_status not in allowed:
            return False

        now = datetime.now(timezone.utc)
        self.status = new_status
        self.updated_at = now

        if new_status == "validated":
            self.validated_at = now
        elif new_status == "approved":
            self.is_approved = True
            self.approved_at = now
            self.approved_by_id = actor_id
        elif new_status == "delivered":
            self.delivered_at = now
        elif new_status == "awaiting_start":
            self.delivered_at = self.delivered_at or now
        elif new_status == "active":
            self.activated_at = now
            if not self.actual_start_date:
                self.actual_start_date = now
            self.is_paused = False
        elif new_status == "paused":
            self.is_paused = True
            self.paused_at = now
            self.pause_count = (self.pause_count or 0) + 1
        elif new_status == "completed":
            self.completed_at = now
        elif new_status == "rejected":
            self.is_approved = False
        elif new_status == "delayed":
            self.delay_count = (self.delay_count or 0) + 1

        return True

    def create_new_version(self, doctor_id: int):
        """Create a new version of this plan for editing."""
        new_version = self.version_number + 0.1
        self.is_current_version = False

        return RehabPlan(
            version_number=new_version,
            parent_plan_id=self.id,
            is_current_version=True,
            is_approved=False,
            status="draft",
            clinic_id=self.clinic_id,
            patient_id=self.patient_id,
            doctor_id=doctor_id,
            diagnosis=self.diagnosis,
            diagnosis_icd_code=self.diagnosis_icd_code,
            diagnosis_stage=self.diagnosis_stage,
            plan_text=self.plan_text,
            duration_weeks=self.duration_weeks,
            duration_days=self.duration_days,
            duration_rationale=self.duration_rationale,
            total_phases=self.total_phases,
            current_phase_number=self.current_phase_number,
            baseline_mobility=self.baseline_mobility,
            baseline_pain_score=self.baseline_pain_score,
            fall_risk=self.fall_risk,
            osteoporosis_risk=self.osteoporosis_risk,
            frailty_risk=self.frailty_risk,
            bleeding_risk=self.bleeding_risk,
            weight_bearing_status=self.weight_bearing_status,
            rom_restrictions=self.rom_restrictions,
            activity_precautions=self.activity_precautions,
            red_flags=self.red_flags,
            stop_criteria=self.stop_criteria,
            emergency_protocol=self.emergency_protocol,
            evidence_sources=self.evidence_sources,
            short_term_goals=self.short_term_goals,
            long_term_goals=self.long_term_goals,
            clinical_interpretation=self.clinical_interpretation,
            protocol_template_id=self.protocol_template_id,
            protocol_version=self.protocol_version,
        )

    def can_be_modified(self) -> bool:
        """Check if plan can be modified directly."""
        return self.status in ("draft", "validated") and not self.is_approved

    def can_be_delivered_to_patient(self) -> bool:
        """Patient never sees plan before APPROVED status."""
        return self.status in ("approved", "delivered", "active")

    def approve(self, doctor_id: int, checklist: dict) -> bool:
        """Approve plan after safety validation."""
        # Red flags were retired with the clearance section (2026-10-01).
        required_checks = ["videos_verified", "progression_defined"]
        for check in required_checks:
            if not checklist.get(check, False):
                return False

        return self.transition_to("approved", actor_id=doctor_id)

    def __repr__(self):
        return f"<RehabPlan(id={self.id}, patient_id={self.patient_id}, v{self.version_number}, status={self.status})>"
