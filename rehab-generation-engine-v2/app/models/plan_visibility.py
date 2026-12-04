"""
Plan Visibility Rules
=====================
Controls what the patient can see of their rehab plan.
Doctor configures; backend enforces; patient never sees raw full plan.
"""

from sqlalchemy import Column, Integer, String, ForeignKey, DateTime, Boolean
from sqlalchemy.sql import func
from app.db.database import Base


class PlanVisibilityRule(Base):
    __tablename__ = "plan_visibility_rules"

    id = Column(Integer, primary_key=True, index=True)

    # ===== LINKS =====
    plan_id = Column(
        Integer, ForeignKey("rehab_plans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # ===== ROLLING WINDOW =====
    # How many days ahead patient can see. nullable=False + server_default keep a
    # NULL out of this column: `default=7` alone is Python-side (ORM inserts only),
    # so rows written by raw SQL / backfills / seed scripts used to store NULL,
    # which 500'd the patient dashboard via min() in PlanSlicer (v1035).
    preview_days = Column(Integer, nullable=False, server_default="7", default=7)
    show_today = Column(Boolean, default=True)
    show_rest_days = Column(Boolean, default=True)  # Show "Rest Day" or hide completely

    # ===== PHASE GATING =====
    current_unlocked_phase = Column(Integer, default=1)
    phase_unlock_mode = Column(String(30), default="doctor_gate")

    # Original v101_missing_tables columns (the approval write path inserts these).
    # The table also has the current_unlocked_phase/phase_unlock_mode pair added by
    # later migrations (v700/v817); both sets coexist in the real schema, but the
    # ORM model historically declared only the later pair — so the create_all-built
    # test schema lacked these and approval writes failed. Definitions mirror v101.
    max_visible_phase = Column(Integer, default=1)
    unlock_mode = Column(String(20), default="manual")
    auto_progress_enabled = Column(Boolean, default=False)
    updated_by = Column(Integer, ForeignKey("users.id"), nullable=True)

    # Tenancy denormalization (migration v947_tenancy_denorm_batch3): nullable=True
    # to match the migration (NOT NULL deferred until backfill completes).
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=True, index=True
    )
    # Options: "auto_time" (unlock by date), "doctor_gate" (requires doctor approval),
    #          "performance" (adherence-based), "hybrid" (time + adherence + doctor)

    # Performance unlock thresholds
    min_adherence_to_unlock = Column(Integer, nullable=True)
    min_days_in_phase = Column(Integer, nullable=True)
    require_doctor_approval = Column(Boolean, default=True)  # Final gate

    # ===== SAFETY LOCKS =====
    auto_lock_on_red_flag = Column(Boolean, default=True)  # Lock progression if red flag
    is_locked = Column(Boolean, default=False)  # Manual lock by doctor
    lock_reason = Column(String(300), nullable=True)
    locked_at = Column(DateTime(timezone=True), nullable=True)
    locked_by = Column(Integer, ForeignKey("users.id"), nullable=True)

    # ===== PATIENT MESSAGES (what they see for locked content) =====
    locked_phase_message = Column(
        String(500), default="Next phase unlocks after your doctor reviews your progress"
    )
    future_content_message = Column(
        String(500), default="Your plan adapts based on your performance"
    )
    rest_day_message = Column(String(300), default="Recovery day - rest is part of healing")

    # ===== TIMESTAMPS =====
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def can_see_phase(self, phase_number: int) -> bool:
        """Check if patient is allowed to see a given phase."""
        if self.is_locked:
            return False
        return phase_number <= self.current_unlocked_phase

    def __repr__(self):
        return f"<PlanVisibilityRule(plan_id={self.plan_id}, preview_days={self.preview_days}, unlocked_phase={self.current_unlocked_phase})>"
