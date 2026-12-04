"""
Type definitions for rehabilitation system.
All exercises, rules, and plans use these types.
"""

from pydantic import BaseModel, Field, ConfigDict
from typing import List, Optional, Dict, Any, Literal
from enum import Enum


class BodySystem(str, Enum):
    NEURO_BRAIN = "NEURO_BRAIN"
    NEURO_SPINE = "NEURO_SPINE"
    NEURO_PERIPHERAL = "NEURO_PERIPHERAL"
    NEURO_VESTIBULAR = "NEURO_VESTIBULAR"
    NEURO_FUNC = "NEURO_FUNC"
    NEURO_OROFAC = "NEURO_OROFAC"


class Specialty(str, Enum):
    NEURO = "neuro"
    ORTHO = "ortho"
    CARDIAC = "cardiac"
    PULMONARY = "pulmonary"
    ONCOLOGY = "oncology"


class Phase(str, Enum):
    ACUTE = "acute"
    SUBACUTE = "subacute"
    CHRONIC = "chronic"
    MAINTENANCE = "maintenance"


class SafetyLevel(str, Enum):
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"


class EvidenceLevel(str, Enum):
    A = "A"
    B = "B"
    C = "C"
    D = "D"


class Exercise(BaseModel):
    """Universal exercise definition."""

    id: str = Field(..., description="Unique exercise ID")
    specialty: Specialty
    canonical_name: str
    display_name: Dict[str, str] = {}
    description: Dict[str, str] = {}
    body_region: str = ""
    body_system: str = ""

    allowed_phases: List[Phase] = []
    safety_level: SafetyLevel = SafetyLevel.MODERATE
    evidence_level: EvidenceLevel = EvidenceLevel.C
    evidence_sources: List[str] = []

    contraindications: List[str] = []
    precautions: List[str] = []
    red_flags: List[str] = []

    default_sets: int = 3
    default_reps: int = 10
    default_hold_seconds: int = 0
    default_rest_seconds: int = 60

    video_url: Optional[str] = None
    image_url: Optional[str] = None
    video_verified: bool = False

    model_config = ConfigDict(use_enum_values=True)


class Contraindication(BaseModel):
    """Clinical contraindication rule."""

    id: str
    condition: str
    severity: Literal["absolute", "relative"]
    affected_exercises: List[str] = []
    affected_body_regions: List[str] = []
    reason: str
    evidence_level: EvidenceLevel = EvidenceLevel.C
    source: str = ""


class DrugInteraction(BaseModel):
    """Medication-exercise interaction."""

    drug_class: str
    drug_names: List[str] = []
    interaction_type: Literal["contraindication", "precaution", "monitoring"]
    affected_exercise_types: List[str] = []
    modification: str = ""
    reason: str = ""


class PlanValidationResult(BaseModel):
    """Result of plan safety validation."""

    is_safe: bool
    errors: List[str] = []
    warnings: List[str] = []
    exercises_checked: int = 0
    contraindications_found: List[Dict[str, Any]] = []
