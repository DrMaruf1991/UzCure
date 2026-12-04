"""Rehab utilities surviving the plan-v2 cutover.

Pre-LLM safety screening + shared types. Plan generation itself moved to
`app.features.plan_generation`; the legacy v6.1 pipeline (claude_rehab_engine,
v61_pipeline, verification_fortress, plan_composer + 60-odd helpers) was
deleted along with its scaffolding.
"""

from .safety_verdicts import SafetyVerdict
from .types import Exercise, Phase, SafetyLevel, EvidenceLevel
