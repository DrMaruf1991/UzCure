"""Teach-back: one comprehension check on a high-impact instruction.

v7 section 27:

    "For selected high-impact medication changes, restrictions, red flags,
     measurement technique, discharge instructions, and preparations, use
     respectful short teach-back: instruction -> explanation -> ONE
     comprehension check -> correction if needed. DO NOT TURN EVERY INTERACTION
     INTO AN EXAM. Repeated misunderstanding becomes an actionable care-team
     signal."

Three constraints are structural here rather than left to a caller's good
manners:

  ONE CHECK PER INSTRUCTION   a unique constraint on (patient, reference) means
                              the same instruction cannot be asked twice, so a
                              job that re-runs cannot turn into an exam.

  HIGH-IMPACT ONLY            `topic` is a closed set. There is no "general"
                              value, so there is nowhere to put a check on
                              something routine.

  MISUNDERSTANDING IS A       `status` reaches `misunderstood` and
  SIGNAL, NOT A SCORE         `care_team_signalled_at` records that a human was
                              told. A patient who does not understand their
                              red-flag instruction is a clinical event, not a
                              failed quiz.

TEXT IS NOT STORED HERE. The question, options and explanation are template
KEYS, resolved by the client in the patient's own language — the same rule used
for document and territory vocabulary. Storing rendered English would make the
check untranslatable, which for a comprehension test aimed at low-literacy
readers would defeat the entire purpose.
"""

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from app.db.database import Base

# The only instructions important enough to interrupt a patient for.
TEACH_BACK_TOPICS = (
    "medication_change",
    "restriction",
    "red_flag",
    "measurement_technique",
    "discharge_instruction",
    "preparation",
)

STATUS_PENDING = "pending"
STATUS_UNDERSTOOD = "understood"
STATUS_MISUNDERSTOOD = "misunderstood"


class PatientTeachBack(Base):
    __tablename__ = "patient_teach_back"
    __table_args__ = (
        # One check per instruction per patient. This is what enforces "do not
        # turn every interaction into an exam" at the schema level.
        UniqueConstraint(
            "patient_id",
            "reference_type",
            "reference_id",
            name="uq_teach_back_patient_reference",
        ),
        Index("ix_teach_back_patient_status", "patient_id", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False, index=True)

    # Which kind of high-impact instruction this is about.
    topic = Column(String(32), nullable=False, index=True)
    # What it refers to: "patient_medication", "rehab_plan", "monitoring_parameter", …
    reference_type = Column(String(40), nullable=False)
    reference_id = Column(Integer, nullable=True)

    # Localisable content: keys, never rendered prose.
    question_key = Column(String(80), nullable=False)
    question_params = Column(JSON, nullable=True)
    # [{"key": "tb_opt_a", "value": "a"}, …] — the client renders each key.
    options = Column(JSON, nullable=False)
    correct_option = Column(String(40), nullable=False)
    explanation_key = Column(String(80), nullable=False)

    status = Column(String(20), nullable=False, default=STATUS_PENDING, index=True)
    attempts = Column(Integer, nullable=False, default=0)
    last_option = Column(String(40), nullable=True)
    answered_at = Column(DateTime(timezone=True), nullable=True)

    # Set when a human was actually told. Distinct from status: it records that
    # the signal was DELIVERED, not merely that the patient struggled.
    care_team_signalled_at = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
