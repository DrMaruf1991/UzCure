"""Separate programme ordering from registry-native clinical stage labels."""

from typing import Any


def phase_namespace_contract() -> dict[str, Any]:
    """Fresh technical context, never a patient-specific clinical phase mapping.

    Keep this separate from PLAN_FIELD_SEMANTICS: that scheduling-specific map
    also participates in verdict reclassification. This metadata does not.
    """
    return {
        "version": "phase-namespaces/1",
        "plan_number_path": "plan.phases.*.phase_number",
        "plan_number_semantics": "programme_sequence_identifier",
        "registry_phase_path": "registry_candidates.*.allowed_phases",
        "registry_phase_semantics": "registry_native_clinical_stage_labels",
        "number_to_registry_label_mapping": None,
        "mapping_status": "not_supplied",
        "interpretation": (
            "Numerical equality or suffix matching between these namespaces does not establish "
            "clinical applicability. Unknown clinical applicability remains unknown; patient "
            "facts, clinical context and registry evidence must still support the exercise."
        ),
    }
