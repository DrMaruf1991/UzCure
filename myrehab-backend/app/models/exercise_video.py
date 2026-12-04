from sqlalchemy import Column, Integer, String, DateTime, Boolean, Text, JSON
from sqlalchemy.sql import func
from app.db.database import Base


class ExerciseVideo(Base):
    __tablename__ = "exercise_videos"

    id = Column(Integer, primary_key=True, index=True)
    video_code = Column(String(50), unique=True, nullable=False)
    exercise_name = Column(String(200), nullable=False)
    target_area = Column(String(100), nullable=True)
    video_url = Column(String(500), nullable=False)
    thumbnail_url = Column(String(500), nullable=True)
    language = Column(String(10), default="en")
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # ===== EDUCATION FIELDS (NEW - Audit Recommendation) =====
    # Patient-friendly explanations for health literacy
    patient_rationale = Column(JSON, nullable=True)
    # Example: {"en": "This helps straighten your knee for walking.", "uz": "Bu yurish uchun tizzani to'g'rilaydi."}

    sensation_guide = Column(JSON, nullable=True)
    # Example: {"normal": "Stretching feeling behind the knee.", "warning": "Sharp stabbing pain inside the joint."}

    # Clinical instructions (for doctors)
    clinical_rationale = Column(Text, nullable=True)
    contraindications = Column(JSON, nullable=True)
    # Example: ["acute_inflammation", "unstable_fracture", "post_op_day_0_3"]

    precautions = Column(JSON, nullable=True)
    # Example: ["avoid_valsalva_if_hypertensive", "supervision_if_fall_risk"]

    # Evidence base
    evidence_level = Column(String(20), nullable=True)  # "A", "B", "C", "D", "expert_opinion"
    evidence_sources = Column(JSON, nullable=True)
    # Example: ["AAOS CPG 2023", "Cochrane Review 2022"]

    # Categorization for protocol matching
    phase_suitability = Column(JSON, nullable=True)
    # Example: ["acute", "subacute", "chronic"]

    difficulty_level = Column(String(20), nullable=True)  # "beginner", "intermediate", "advanced"
    equipment_needed = Column(JSON, nullable=True)
    # Example: ["theraband", "chair", "wall"]
