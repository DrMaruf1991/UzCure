"""
RehabPhase Model
================
Phases within a rehabilitation plan.
Each phase has:
- Clinical goals
- Entry/exit criteria
- Duration (flexible, not fixed)
- Allowed/prohibited interventions
"""

from sqlalchemy import Column, Integer, ForeignKey, DateTime, Boolean, Text, Numeric
from sqlalchemy.sql import func

from app.db.database import Base


class RehabPhase(Base):
    __tablename__ = "rehab_phases"

    id = Column(Integer, primary_key=True, index=True)

    # Link to rehab plan
    plan_id = Column(
        Integer, ForeignKey("rehab_plans.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # Tenancy denormalization (migration v947_tenancy_denorm_batch3): the table
    # carries its own clinic_id for direct clinic-scoped filtering. nullable=True
    # to match the migration (NOT NULL deferred until backfill completes). Without
    # this column the ORM model the test harness builds via create_all diverges
    # from the real (migration-built) schema and approval writes fail.
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=True, index=True
    )

    # Phase identification
    phase_number = Column(Integer, nullable=False)  # 1, 2, 3...
    phase_name = Column(
        Text, nullable=False
    )  # "Acute", "Subacute", "Strengthening", "Return to Activity"

    # Clinical goals (what we want to achieve)
    clinical_goals = Column(Text, nullable=True)  # JSON or comma-separated

    # Entry criteria (when patient can START this phase)
    entry_criteria = Column(Text, nullable=True)
    # e.g., "Pain < 4/10, ROM > 90 degrees, No swelling"

    # Exit criteria (when patient can PROGRESS to next phase)
    exit_criteria = Column(Text, nullable=True)
    regression_criteria = Column(Text, nullable=True)  # When to go back to previous phase
    # e.g., "Full ROM, Pain < 2/10, Can walk 500m without aid"

    # Duration
    expected_duration_days = Column(Integer, nullable=True)  # Estimated, not fixed
    min_duration_days = Column(Integer, nullable=True)  # Minimum safe duration
    max_duration_days = Column(Integer, nullable=True)  # Maximum before reassessment

    # Interventions
    allowed_interventions = Column(Text, nullable=True)  # What exercises/activities are OK
    prohibited_interventions = Column(Text, nullable=True)  # What to AVOID

    # Load parameters (percentage of max)
    max_pain_threshold = Column(Integer, default=5)  # Stop if pain exceeds this
    max_load_percentage = Column(Numeric(5, 2), default=100.0)  # % of prescribed load

    # Status
    is_current = Column(Boolean, default=False)  # Is this the active phase?
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<RehabPhase(id={self.id}, phase={self.phase_number}, name={self.phase_name})>"
