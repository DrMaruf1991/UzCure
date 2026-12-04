"""Test fixtures for plan_generation v2.

Fixtures:
  - golden_cases: list of dicts loaded from tests/integration/golden_cases/cases.json
  - sample_command: a default GeneratePlanCommand fixture
  - sample_plan_payload: a minimal valid `submit_plan` tool_input dict

Real-DB integration fixtures (Postgres TestClient) live in
tests/conftest.py and are reused via pytest's standard discovery.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.features.plan_generation.domain import (
    GeneratePlanCommand,
    PlanLanguage,
)


GOLDEN_CASES_PATH = (
    Path(__file__).resolve().parents[2] / "integration" / "golden_cases" / "cases.json"
)


@pytest.fixture
def golden_cases() -> list[dict[str, Any]]:
    return json.loads(GOLDEN_CASES_PATH.read_text(encoding="utf-8"))


@pytest.fixture
def sample_command() -> GeneratePlanCommand:
    return GeneratePlanCommand(
        doctor_id=1,
        clinic_id=1,
        patient_id=None,
        patient_gender="female",
        case_history_text="72-year-old female, post total knee arthroplasty 5 days ago. ROM 0-70 degrees. Pain 4/10.",
        output_language=PlanLanguage.UZ,
        clinician_override=False,
    )


@pytest.fixture
def sample_plan_payload() -> dict[str, Any]:
    """Minimal valid tool_input matching the strict output schema."""
    return {
        "plan_metadata": {
            "patient_name": "Anonim",
            "patient_id": "0",
            "diagnosis_short": "Tizza protezi reabilitatsiyasi",
            "start_date": str(date.today()),
            "total_duration_weeks": 8,
            "total_duration_days": 56,
            "reward_day": "Yakshanba",
            "post_discharge_cap_weeks": 8,
            "post_discharge_note": "Mustaqil mashqlarni davom ettiring.",
        },
        "phases": [
            {
                "phase_number": 1,
                "phase_name": "Faza 1 — O'tkir",
                "duration": "1-haftalik",
                "goal": "Og'riq nazorati va ROM tiklash",
                "exercises": [
                    {
                        "name": "Quadriceps siqish",
                        "sets": 3,
                        "reps": 10,
                        "duration_minutes": None,
                        "frequency": "Kuniga 3 marta",
                        "days_per_week": 7,  # stated integer is the cadence (SPEC-X8)
                        "notes": "Yotgan holatda",
                        "has_video": False,
                        "exercise_id": "FIXTURE-EX-1",
                    }
                ],
            }
        ],
        "medication_schedule": [],
        "drug_interactions": [],
        "diet_plan": {
            "tailored_for": ["Post-op reabilitatsiya"],
            "recommended_foods": [],
            "foods_to_avoid": [],
            "supplements": [],
            "additional_recommendations": [],
        },
        "safety_alerts": [
            {
                "alert": "Yiqilish xavfi",
                "detail": "Mashqlar paytida muvozanat ushlash uchun yordam bering.",
            }
        ],
        "actions": {
            "approve_button": "Tasdiqlash",
            "edit_button": "Tahrirlash",
            "reject_button": "Rad etish",
        },
        "claim_provenance": [
            {
                "claim_path": path,
                "claim_text": "fixture claim",
                "evidence_pmids": ["1"],
                "applicability": "applicable",
                "conflict_status": "clear",
                "freshness_status": "current",
            }
            for path in (
                "phases.0.goal",
                "safety_alerts.0",
            )
        ],
    }
