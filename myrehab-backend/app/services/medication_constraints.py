"""
Medication → Rehab Constraint Service (v6 DEPRECATION STUB)
===========================================================

2026-04-22 v6 — hardcoded MEDICATION_CONSTRAINTS dict (489 lines, ~42 drugs)
DELETED per UzCure vision: "no hardcoding, universal prompt for all medical
data repo and non-repo, from exercises to drugs."

Per-patient drug-exercise safety rules are now produced by Claude through
the UNIVERSAL DRUG ANALYSIS block in claude_rehab_engine.py, which:
  1. Identifies drug INN + WHO ATC code in any language/script/brand
  2. Applies the drug-class → exercise-safety table embedded in the prompt
  3. For unknown drugs, calls search_medical_evidence (PubMed)
  4. Flags low-confidence drugs into _drugs_requiring_verification and
     sets _requires_doctor_approval=true

This stub keeps the import surface backward-compatible so legacy endpoints
(plan_approval.py, plan_save.py, constraints.py) do not crash. All functions
return empty data and log a deprecation warning with the v6 migration path.
"""

from typing import List, Dict, Any
import logging

logger = logging.getLogger(__name__)

# Empty dict — callers that iterate over it produce no hardcoded output.
MEDICATION_CONSTRAINTS: Dict[str, Dict[str, Any]] = {}

# 2026-04-22 v6: COMORBIDITY_CONSTRAINTS was a parallel hardcoded dict
# (diabetes, CKD, CHF, etc. → exercise-constraint rules). Same v6 treatment:
# empty dict so callers that iterate/lookup get nothing. Per-patient
# comorbidity-aware safety is produced by Claude via:
#   - the MANDATORY PER-PATIENT CONTENT prompt block (item 3 references
#     each comorbidity's ICD-10)
#   - the drug_exercise_interaction_matrix (class-based safety table)
#   - safety_gate + safety_gate_v2 + DB condition_phase_rules (for the
#     narrow subset of clinical-danger rules retained by design)
COMORBIDITY_CONSTRAINTS: Dict[str, Dict[str, Any]] = {}


def _v6_deprecation(caller: str) -> None:
    """Single deprecation log — callers see the v6 migration instruction."""
    logger.warning(
        "[v6-deprecated] %s called — MEDICATION_CONSTRAINTS hardcoded "
        "dict was removed in v6. Drug-exercise safety is now produced "
        "per-patient by Claude via the UNIVERSAL DRUG ANALYSIS prompt. "
        "Update the caller to read drug_exercise_interaction_matrix "
        "from the plan output.",
        caller,
    )


def get_medication_constraints(med_name: str) -> Dict[str, Any]:
    """v6 stub: returns empty-but-valid shape.

    The schema in ``app/schemas/responses.py`` expects ``class``,
    ``constraints``, ``exercise_flags``. Returning empty lists/dicts lets the
    API respond with ``constraints: []`` instead of a 500 error. UI should
    now surface the Claude-produced drug_exercise_interaction_matrix from
    the plan instead of calling this legacy endpoint.
    """
    _v6_deprecation(f"get_medication_constraints({med_name!r})")
    return {
        "class": "unknown",
        "constraints": [],
        "exercise_flags": {},
        "_v6_migration_note": (
            "Hardcoded drug registry deleted. See "
            "plan.drug_exercise_interaction_matrix for per-patient data."
        ),
    }


def analyze_patient_constraints(
    medications: List[Any], *args: Any, **kwargs: Any
) -> Dict[str, Any]:
    """v6 stub: no hardcoded analysis. Returns empty constraints.

    The plan produced by claude_rehab_engine already contains
    ``drug_exercise_interaction_matrix`` with per-patient analysis.
    """
    _v6_deprecation(f"analyze_patient_constraints(meds={len(medications or [])})")
    return {
        "overall_constraints": [],
        "per_drug": [],
        "exercise_flags": {},
        "_v6_migration_note": (
            "Hardcoded drug-exercise rules deleted. Per-patient analysis "
            "is now in plan.drug_exercise_interaction_matrix."
        ),
    }


def get_exercise_contraindications(medications: List[Any], *args: Any, **kwargs: Any) -> List[str]:
    """v6 stub: returns empty list.

    Per-exercise contraindication reasoning is in the plan's
    exercise.contraindicated_for list produced by Claude, using the
    patient's actual drug + comorbidity combination.
    """
    _v6_deprecation(f"get_exercise_contraindications(meds={len(medications or [])})")
    return []


def get_comorbidity_constraints(condition: str) -> Dict[str, Any]:
    """v6 stub: empty shape. Comorbidity-aware exercise constraints are
    produced per-patient by Claude via the MANDATORY PER-PATIENT CONTENT
    prompt block (item 3 cites the patient's actual ICD-10 codes)."""
    _v6_deprecation(f"get_comorbidity_constraints({condition!r})")
    return {
        "class": "unknown",
        "constraints": [],
        "exercise_flags": {},
        "_v6_migration_note": (
            "Hardcoded comorbidity registry deleted. Per-patient analysis "
            "is in the plan's phases[].exercises[].contraindicated_for."
        ),
    }
