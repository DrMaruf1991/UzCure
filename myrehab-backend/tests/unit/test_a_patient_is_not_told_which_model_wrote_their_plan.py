"""The patient's own plan payload must not carry vendor identity.

`/plans/my/active` and `/plans/my/current` shipped `ai_model_version` and
`ai_provider` to the PATIENT -- three lines above the comments that redact
comorbidities, medications and rehab implications from the same view. Which
model wrote the plan is nothing a patient can act on, and naming a vendor on a
clinical document invites a judgement about their care that belongs to their
clinician.

The web client had already stopped RENDERING these. That is not the same as not
sending them: the audit's own rule is that frontend hiding is never a control,
and any other client -- mobile, a future integration, a curious browser
devtools -- still received them.

Operator provenance is unchanged. `rehab_plans.ai_provider` and `engine_version`
are still stored and still exposed on the doctor and audit surfaces; only the
patient-facing projection is cleared.
"""

from __future__ import annotations

import inspect
import re


def test_the_patient_projection_sends_no_vendor_identity():
    from app.api.endpoints import plans

    src = inspect.getsource(plans._get_patient_plan_detail)
    for field in ("ai_model_version", "ai_provider"):
        m = re.search(rf'"{field}":\s*([^,\n]+)', src)
        assert m, f"{field} disappeared from the patient projection entirely"
        assert m.group(1).strip() == "None", (
            f'{field} is populated as {m.group(1).strip()!r} on the PATIENT view'
        )


def test_the_patient_view_still_redacts_what_it_always_did():
    """Guard against a change that trades one leak for another."""
    from app.api.endpoints import plans

    src = inspect.getsource(plans._get_patient_plan_detail)
    for field in ("comorbidities", "medications", "rehab_implications"):
        assert re.search(rf'"{field}":\s*\[\]', src), (
            f"{field} must stay redacted from the patient view"
        )


def test_operator_provenance_is_not_destroyed():
    """Clearing the patient projection must not erase the record itself."""
    from app.models.rehab_plan import RehabPlan

    cols = {c.name for c in RehabPlan.__table__.columns}
    assert "ai_provider" in cols
    assert "engine_version" in cols
