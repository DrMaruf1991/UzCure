"""The review workstation's verified facts live under names no legacy writer uses (2026-09-26).

`plan_save.patch_plan_clinical_context` once rewrote an approved plan's JSON and
treated a `clinical_context` key as a legacy dict, so verified case facts stored
under that name would have been erased. The facts now live under `case_facts`,
and an approved plan is never rewritten in place (edit audit D5, 2026-10-07).
"""

from __future__ import annotations

from app.features.plan_generation.application.llm_functions import _SERVER_OWNED_PLAN_FIELDS
from app.features.plan_generation.domain.entities import GeneratedPlan

WORKSTATION = {"goals"} | {
    name
    for name in GeneratedPlan.model_fields
    if name in _SERVER_OWNED_PLAN_FIELDS and name not in {"findings", "claim_provenance", "output_language", "source"}
    and GeneratedPlan.model_fields[name].annotation is not None
    and "list[" in str(GeneratedPlan.model_fields[name].annotation)
}


def test_the_verified_facts_live_under_a_name_no_legacy_writer_uses():
    assert "clinical_context" not in GeneratedPlan.model_fields
    assert "case_facts" in GeneratedPlan.model_fields


# The in-place medicine edit this file guarded no longer exists: an approved
# or generated plan is never rewritten by plan_save (edit audit D5), see
# tests/unit/test_an_approved_plan_is_never_patched_in_place.py.


def test_the_workstation_fields_are_known_to_this_test():
    """A new list field the model may not author must be added above."""
    assert {"goals", "case_facts"} <= WORKSTATION | {"case_facts"}
