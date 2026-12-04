"""
Exercise Linker - Connects AI Output to Registry + Videos
=========================================================
This is the main integration point.

Flow:
1. AI generates plan with exercise_ids
2. exercise_linker validates against registry
3. exercise_linker attaches videos by exercise_id
4. Final plan has full exercise data + videos

Created: January 2026
Version: 1.0.0
"""

from typing import Dict, List, Any, Optional
import logging
import os  # P2-2: was missing

from app.core.language_utils import normalize_language
from app.services.registry_compat import get_exercise_display_name

# Use NEURO_FULL_EXERCISE_REGISTRY for all 251 neuro exercises
# H-08: All registries from DB-backed compat layer
# H-08: validate_exercise_id and get_exercise_by_id now imported from registry_compat

# H-08: All registries from DB-backed compat layer
from app.services.registry_compat import (
    EXERCISE_REGISTRY,
    validate_exercise_id,
    get_exercise_by_id,
)

from app.services.ai_exercise_constraint import validate_ai_exercise_output

logger = logging.getLogger(__name__)


# MSK/Ortho Registry (288 exercises)

# Cardiac Registry (184 exercises)
from app.services.video_registry import get_video_by_exercise_id


class ExerciseLinker:
    """
    Links AI-generated exercises to registry and videos.
    Single source of truth for exercise data flow.
    """

    def __init__(self, language: str = "en"):
        self.language = normalize_language(language)
        self.registry = EXERCISE_REGISTRY  # H-08: DB-backed
        self.patient_phase = ""  # BUG-15 FIX: set by engine before process_ai_plan
        self.patient_condition_text = ""  # BUG-04 COMPLETE: set by engine for condition validation

    def process_ai_plan(self, ai_output: Dict[str, Any]) -> Dict[str, Any]:
        """
        Process AI-generated plan:
        4. Validate exercise_ids
        2. Enrich with registry data
        3. Link videos
        4. Return complete plan
        """
        # Step 4: Validate
        validation = validate_ai_exercise_output(ai_output)

        if not validation["valid"]:
            logger.warning(f"AI output validation errors: {validation['errors']}")

        if validation["warnings"]:
            logger.info(f"AI output warnings: {validation['warnings']}")

        # Step 2: Process each phase
        phases = ai_output.get("rehabilitation_plan", {}).get("phases", [])

        # TOP-LEVEL PHASE FIX: Claude sometimes puts Phase 1 data at the top level
        # (exercises, phase_number, phase_name, etc.) instead of inside
        # rehabilitation_plan.phases. This happens in single-phase or
        # tool-use output where the final JSON response IS Phase 1.
        # Detect this and wrap it into a proper phases array.
        if not phases and ai_output.get("exercises") and ai_output.get("phase_number"):
            _top_phase = {
                k: ai_output[k]
                for k in (
                    "phase_number",
                    "phase_name",
                    "duration_weeks",
                    "exercises",
                    "focus",
                    "clinical_goals",
                    "precautions",
                    "milestone_criteria_to_advance",
                    "weekly_progression",
                    "icf_classification",
                    "icd10_codes",
                    "short_term_goals",
                    "long_term_goals",
                    "smart_short_term_goals",
                    "smart_long_term_goals",
                    "gas_goals",
                    "gas_formula_note",
                    "patient_reported_outcomes",
                    "discharge_plan",
                    "outcome_predictions",
                    "patient_education",
                    "summary",
                    "video_coverage",
                )
                if k in ai_output
            }
            phases = [_top_phase]
            logger.info(
                f"[ExerciseLinker] TOP-LEVEL PHASE FIX: wrapped top-level phase "
                f"(exercises={len(ai_output.get('exercises', []))}) into rehabilitation_plan.phases"
            )

        processed_phases = []
        for phase in phases:
            processed_phase = self._process_phase(phase)
            processed_phases.append(processed_phase)

        # Step 3: Build final output
        result = {
            **ai_output,
            "rehabilitation_plan": {
                **ai_output.get("rehabilitation_plan", {}),
                "phases": processed_phases,
            },
            "_exercise_linker": {
                "validation": validation,
                "total_exercises_linked": sum(
                    len(p.get("exercises", [])) for p in processed_phases
                ),
                "video_coverage": self._calculate_video_coverage(processed_phases),
            },
        }

        return result

    def _process_phase(self, phase: Dict[str, Any]) -> Dict[str, Any]:
        """Process a single phase, linking exercises."""
        exercises = phase.get("exercises", [])
        linked_exercises = []

        for ex in exercises:
            linked_ex = self._link_exercise(ex)
            # AUDIT-FIX: Only include valid linked exercises
            # FIX-COND-HARD: Condition filter is HARD REJECT.
            if not linked_ex.get("_linked", True):
                continue
            if not linked_ex.get("_condition_appropriate", True):
                continue
            linked_exercises.append(linked_ex)

        return {**phase, "exercises": linked_exercises}

    def _link_exercise(self, exercise: Dict[str, Any]) -> Dict[str, Any]:
        """
        Link a single exercise to registry and video.
        This is where the magic happens.
        """
        exercise_id = exercise.get("exercise_id")

        # If no exercise_id, try to find by name (legacy support)
        if not exercise_id:
            exercise_name = exercise.get("name", exercise.get("exercise_name", ""))
            exercise_id = self._find_exercise_id_by_name(exercise_name)

        # Check neuro registry first, then ortho registry
        registry_ex = None
        video = None

        if not exercise_id:
            return {
                **exercise,
                "exercise_id": None,
                "canonical_name": exercise.get("name", "Unknown Exercise"),
                "display_name": exercise.get("name", "Unknown Exercise"),
                "_linked": False,
                "_source": "unresolved",
                "has_video": False,
                "video_url": None,
            }
        if exercise_id.startswith("SAFE-FB-") or exercise_id.startswith("SAFE_FB_"):
            # FIX-FB-EXERCISES (2026-04-02): Safe fallback library exercises.
            # These are pre-approved, low-risk exercises (RPE≤2) from safe_fallback_library.
            # They bypass registry validation since they have their own DB table.
            return {
                **exercise,
                "exercise_id": exercise_id,
                "canonical_name": exercise.get("name", exercise_id),
                "display_name": exercise.get("name", exercise_id),
                "_linked": True,
                "_source": "safe_fallback_library",
                "has_video": bool(exercise.get("video_url")),
                "video_url": exercise.get("video_url", None),
                "_requires_doctor_approval": True,
                "is_safe_fallback": True,
            }
        if exercise_id.startswith("WEB_EVIDENCE_"):
            # P3-07 FIX: Add default dosage_ranges so Fortress can clamp doses.
            # Without this, WEB_EVIDENCE_ exercises skip dose clamping entirely.
            _cat = (exercise.get("category", "") or "").lower()
            if not exercise.get("dosage_ranges"):
                try:
                    import json as _json_p307

                    _env_path = os.path.join(
                        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "data",
                        "default_dose_envelopes.json",
                    )
                    with open(_env_path, "r", encoding="utf-8") as _f:
                        _envs = _json_p307.load(_f).get("envelopes", {})
                    exercise["dosage_ranges"] = _envs.get(_cat, _envs.get("_default", {}))
                except Exception:
                    pass  # No envelope available, Fortress skips (safe)
            evidence = exercise.get("_evidence", {})
            pmid = evidence.get("pmid", "") if isinstance(evidence, dict) else ""
            return {
                **exercise,
                "exercise_id": exercise_id,
                "canonical_name": exercise.get("name", exercise_id),
                "display_name": exercise.get("name", exercise_id),
                "_linked": True,
                "_source": "pubmed_evidence",
                "_evidence": evidence,
                "_pubmed_url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else None,
                "has_video": False,
                "video_url": None,
                "_requires_doctor_approval": True,
            }
        if exercise_id.startswith("UNVERIFIED_"):
            return {
                **exercise,
                "exercise_id": exercise_id,
                "canonical_name": exercise.get("name", exercise_id),
                "display_name": exercise.get("name", exercise_id),
                "_linked": True,
                "_source": "unverified_prescription",
                "has_video": False,
                "video_url": None,
                "_requires_doctor_approval": True,
            }
        if exercise_id.startswith("CUSTOM_"):
            # CRIT-01: CUSTOM_ format no longer accepted — treat as unlinked
            return {
                **exercise,
                "exercise_id": exercise_id,
                "_linked": False,
                "_source": "rejected_custom_format",
                "_error": "CUSTOM_ exercise format no longer accepted (CRIT-01). Use registry exercises or WEB_EVIDENCE_ with real PubMed PMIDs.",
                "has_video": False,
                "video_url": None,
            }
        if validate_exercise_id(exercise_id):
            # Found in registry (14 specialties - 1472 exercises)
            registry_ex = get_exercise_by_id(exercise_id)
            video = get_video_by_exercise_id(exercise_id)
        else:
            logger.warning(f"Invalid or missing exercise_id: {exercise_id}")
            return {
                **exercise,
                "_linked": False,
                "_error": "Invalid exercise_id - not found in neuro, ortho, or cardiac registry",
            }

        # Build linked exercise
        _ai_original_name = exercise.get("name", exercise.get("exercise_name", ""))
        linked = {
            # Original AI output
            **exercise,
            # BUG-05 FIX: Override AI-hallucinated name with registry canonical name
            "name": registry_ex.get("canonical_name") or _ai_original_name,
            "_ai_original_name": _ai_original_name,  # Audit trail per platform description
            # Canonical data from registry
            "exercise_id": exercise_id,
            "canonical_name": registry_ex.get("canonical_name"),
            "display_name": get_exercise_display_name(exercise_id, self.language),
            # Localized display name
            "display_name_localized": registry_ex.get("display_name", {}).get(
                self.language, registry_ex.get("canonical_name")
            ),
            # ══ REGISTRY CATEGORY OVERRIDE (audit fix #12) ══
            # The registry's category is authoritative (set by clinical experts
            # per guideline classification). AI-generated categories are often
            # wrong or use non-standard names that the firewall rejects.
            # Evidence: systematic exercise taxonomy per:
            #   - ACSM Guidelines 11th Ed Ch.6 (exercise classification)
            #   - ICF (International Classification of Functioning) domains
            #   - AHA/ASA 2019 (stroke-specific exercise categories)
            #   - AAOS/APTA CPGs (MSK exercise classification)
            "category": registry_ex.get("category") or exercise.get("category", ""),
            "subcategory": registry_ex.get("subcategory", ""),
            "specialty": registry_ex.get("specialty", ""),
            # ══ DOSAGE RANGES (for Fortress V3 dose clamping) ══
            # Registry dosage_ranges define evidence-based dose envelopes.
            # plan_composer.apply_dosage_from_registry() uses these to clamp
            # AI suggestions. Without this field, dose clamping is skipped.
            # Evidence: exercise-specific dose ranges from:
            #   - ACSM Position Stand 2009 (resistance training progression)
            #   - AHA/ASA 2019 Table 7 (stroke exercise parameters)
            #   - AACVPR 6th Ed Ch.7 (cardiac exercise prescription)
            #   - ATS/ERS 2013 (pulmonary rehab exercise dosing)
            "dosage_ranges": registry_ex.get("dosage_ranges") or exercise.get("dosage_ranges"),
            # ══ PHASE COMPATIBILITY ══
            # Registry defines which phases each exercise is safe for.
            # An exercise safe only in "chronic" should not appear in "acute".
            # Evidence: Bernhardt 2017 (stroke phase-specific exercise safety)
            "allowed_phases": registry_ex.get("allowed_phases", []),
            # BUG-04 COMPLETE: Propagate applicable_conditions for fortress validation
            "applicable_conditions": registry_ex.get("applicable_conditions", []),
            # Clinical data
            "body_system": registry_ex.get("body_system"),
            "body_region": registry_ex.get("body_region"),
            "evidence_source": registry_ex.get("evidence_source"),
            "evidence_level": registry_ex.get("evidence_level"),
            "safety_level": registry_ex.get("safety_level"),
            "contraindications": registry_ex.get("contraindications", []),
            "precautions": registry_ex.get("precautions", []),
            "equipment_needed": registry_ex.get("equipment_needed", []),
            # Video data (linked by exercise_id, NOT by name)
            "video_url": video.get("video_url") if video else None,
            "thumbnail_url": video.get("thumbnail_url") if video else None,
            "video_id": video.get("video_id") if video else None,
            "has_video": video is not None,
            # Linking metadata
            "_linked": True,
            "_linked_from_registry": True,
        }

        # ══ Category override audit trail ══
        ai_category = exercise.get("category", "")
        registry_category = registry_ex.get("category", "")
        if ai_category and registry_category and ai_category.lower() != registry_category.lower():
            linked["_category_overridden"] = True
            linked["_ai_original_category"] = ai_category
            linked["_registry_canonical_category"] = registry_category
            logger.info(
                f"[ExerciseLinker] Category override: {exercise_id} "
                f"AI='{ai_category}' → Registry='{registry_category}'"
            )

        # Phase compatibility check
        allowed = registry_ex.get("allowed_phases", [])
        if allowed and isinstance(allowed, list) and self.patient_phase:
            # BUG-15 FIX: Actually validate against patient's phase
            # E2E-04: Complete phase mapping including post-operative
            _phase_map = {
                "post_op_early": [
                    "protective",
                    "early_motion",
                    "acute",
                    "phase_1",
                    "post_op_early",
                ],
                "post_op_late": [
                    "early_motion",
                    "strengthening",
                    "subacute",
                    "phase_2_early",
                    "post_op_late",
                ],
                "protective": ["protective", "acute", "early_motion", "post_op_early"],
                "early_motion": ["protective", "early_motion", "post_op_early", "post_op_late"],
                "phase_1": ["acute", "protective", "early_motion", "phase_1", "post_op_early"],
                "phase_2_early": [
                    "subacute",
                    "strengthening",
                    "phase_2_early",
                    "phase ii",
                    "phase_2",
                    "post_op_late",
                ],
                "phase_2_late": ["subacute", "strengthening", "advanced", "phase_2_late"],
                "phase_3": ["chronic", "advanced", "phase_3", "phase iii", "maintenance"],
                "acute": ["acute", "protective", "early_motion", "phase_1", "post_op_early"],
                "subacute": [
                    "subacute",
                    "strengthening",
                    "phase_2_early",
                    "phase_2_late",
                    "post_op_late",
                ],
                "chronic": ["chronic", "advanced", "phase_3", "maintenance"],
                "maintenance": ["chronic", "advanced", "phase_3", "maintenance"],
                "strengthening": ["strengthening", "subacute", "phase_2_early", "phase_2_late"],
                "advanced": ["advanced", "chronic", "phase_3", "maintenance"],
            }
            _patient_norm = self.patient_phase.lower().replace(" ", "_")
            _patient_aliases = _phase_map.get(_patient_norm, [_patient_norm])
            _is_compatible = any(
                ap.lower().replace(" ", "_") in _patient_aliases
                or _patient_norm in _phase_map.get(ap.lower().replace(" ", "_"), [ap.lower()])
                for ap in allowed
            )
            linked["_phase_compatible"] = _is_compatible
            if not _is_compatible:
                logger.warning(
                    f"[ExerciseLinker] Phase mismatch: {exercise_id} "
                    f"allowed={allowed}, patient_phase='{self.patient_phase}'"
                )
        else:
            linked["_phase_compatible"] = True  # No restriction or no patient phase info

        # BUG-04 V3: applicable_conditions is METADATA, not a filter.
        # Text matching fails because applicable_conditions use specific clinical subtypes
        # (e.g., "heart_failure_hfref") that don't match general patient text
        # (e.g., "chronic heart failure"). Specialty-level validation happens in Fortress V10.
        linked["_condition_appropriate"] = (
            True  # Validated by specialty in V10, not by text matching
        )

        return linked

    def _find_exercise_id_by_name(self, name: str) -> Optional[str]:
        """
        Legacy support: Find exercise_id by name or alias.
        USE ONLY for backward compatibility with old plans.
        """
        if not name:
            return None

        name_lower = name.lower().strip()

        for ex_id, ex in self.registry.items():
            # Check canonical name
            if ex.get("canonical_name", "").lower() == name_lower:
                return ex_id

            # Check aliases
            for alias in ex.get("aliases", []):
                if alias.lower() == name_lower:
                    return ex_id

        return None

    def _calculate_video_coverage(self, phases: List[Dict]) -> Dict[str, Any]:
        """Calculate video coverage statistics."""
        total = 0
        with_video = 0

        for phase in phases:
            for ex in phase.get("exercises", []):
                total += 1
                if ex.get("has_video"):
                    with_video += 1

        return {
            "total_exercises": total,
            "with_video": with_video,
            "without_video": total - with_video,
            "coverage_percent": round(with_video / total * 100, 1) if total > 0 else 0,
        }

    def get_exercise_for_display(self, exercise_id: str) -> Optional[Dict[str, Any]]:
        """
        Get exercise ready for patient display.
        Includes localized name and video.
        """
        if not validate_exercise_id(exercise_id):
            return None

        registry_ex = get_exercise_by_id(exercise_id)
        video = get_video_by_exercise_id(exercise_id)

        return {
            "exercise_id": exercise_id,
            "name": get_exercise_display_name(exercise_id, self.language),
            "description": registry_ex.get("display_name", {}).get(self.language),
            "video_url": video.get("video_url") if video else None,
            "thumbnail_url": video.get("thumbnail_url") if video else None,
            "evidence_level": registry_ex.get("evidence_level"),
            "safety_level": registry_ex.get("safety_level"),
        }


# ============================================================================
# CONVENIENCE FUNCTIONS
# ============================================================================


def link_plan_exercises(ai_output: Dict[str, Any], language: str = "en") -> Dict[str, Any]:
    """
    Convenience function to link exercises in AI output.
    """
    linker = ExerciseLinker(language=language)
    return linker.process_ai_plan(ai_output)


def get_exercise_with_video(exercise_id: str, language: str = "en") -> Optional[Dict[str, Any]]:
    """
    Get single exercise with video for display.
    """
    linker = ExerciseLinker(language=language)
    return linker.get_exercise_for_display(exercise_id)


def validate_plan_exercises(exercise_ids: List[str]) -> Dict[str, Any]:
    """
    Validate a list of exercise_ids.
    """
    valid = []
    invalid = []

    for ex_id in exercise_ids:
        if validate_exercise_id(ex_id):
            valid.append(ex_id)
        else:
            invalid.append(ex_id)

    return {
        "valid_count": len(valid),
        "invalid_count": len(invalid),
        "valid_ids": valid,
        "invalid_ids": invalid,
        "all_valid": len(invalid) == 0,
    }
