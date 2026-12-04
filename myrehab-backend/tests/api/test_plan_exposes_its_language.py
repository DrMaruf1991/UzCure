"""A plan must declare the language its clinical text is written in.

v8 §VI.4. Verified on production: a patient whose interface is English is shown
safety-critical text in Uzbek —

    red flag         "Mashq paytida yiqilish yoki muvozanatni tiklay olmaslik"
    stop instruction "Mashqni darhol to'xtating, bemorni xavfsiz o'tqazing"
                     ("stop the exercise immediately, seat or lay the patient
                      safely")
    diagnosis        "8 hafta oldingi ishemik insult"

— on plan 9, which is doctor-approved (approved_by_id=1).

Serving that text verbatim is CORRECT and must not change. `output_language`
records the language a plan was generated in, and re-translating clinician-
approved clinical content at render time would show the patient words no
clinician approved.

The defect is that `output_language` never reached the wire, so the interface
could not know the plan was in another language, could not say so, and could not
offer anything. A patient reading a stop instruction they cannot read had no
signal that one existed.

These tests pin the field onto the contract. They deliberately do NOT assert what
the interface does with it: whether a language-mismatched plan should also be
blocked from delivery is a clinical decision, recorded in v8 §VI.4.

ActivePlanDetail's own comment describes this bug's shape exactly — "an omitted
field here is silently lost on the wire even when the endpoint composed it
correctly" — which is why this is asserted on the schema and not only on a
handler.
"""

from __future__ import annotations

import inspect

from app.schemas.plan import ActivePlanDetail


def test_the_plan_contract_carries_its_language():
    """Without this field the interface cannot tell a reader the plan is not in
    their language."""
    assert "output_language" in ActivePlanDetail.model_fields, (
        "ActivePlanDetail does not expose output_language; the patient interface "
        "cannot know what language the clinical text is in"
    )


def test_the_language_field_is_optional_so_legacy_plans_still_serialize():
    """A plan row written before the field was surfaced must not fail validation
    — losing an entire plan payload would be far worse than an unknown language."""
    field = ActivePlanDetail.model_fields["output_language"]
    assert field.default is None, "output_language must default to None, not a guess"
    detail = ActivePlanDetail(plan_id=1)
    assert detail.output_language is None


def test_the_language_survives_serialization():
    """The field has to be on the WIRE, not merely on the model. FastAPI
    serializes through this class, so a field the schema drops is invisible to
    the client even when the endpoint set it."""
    payload = ActivePlanDetail(plan_id=1, output_language="uz").model_dump()
    assert payload["output_language"] == "uz"


def test_the_endpoint_actually_sets_it():
    """The gap this closes was the endpoint composing a payload the schema then
    discarded. Pinned on the builder's source because reaching it end to end
    needs a full clinical fixture graph, and the risk here is one line of wiring.
    """
    from app.api.endpoints import plans

    src = inspect.getsource(plans._get_patient_plan_detail)
    assert '"output_language"' in src, (
        "the plan detail builder no longer reports the plan's language"
    )


def test_clinical_text_is_not_translated_anywhere_in_the_builder():
    """The fix must stay a DISCLOSURE, never a translation.

    Machine-translating clinician-approved clinical text would be worse than the
    defect it replaces: the patient would read a stop instruction no clinician
    ever approved. This guards that nobody 'improves' the fix into one.
    """
    from app.api.endpoints import plans

    src = inspect.getsource(plans._get_patient_plan_detail).lower()
    # Precise needles only. An earlier version of this test also matched a bare
    # "_(", which occurs in ordinary Python identifiers and flagged the builder
    # falsely — a guard that cries wolf gets deleted, so it has to be exact.
    for forbidden in ("translate(", "gettext(", "translator(", ".translate"):
        assert forbidden not in src, (
            f"plan detail builder appears to translate clinical text ({forbidden!r}); "
            "approved clinical content must be served verbatim"
        )
