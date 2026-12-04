"""API metadata describes supported behavior without unsupported status claims.

Both stale claims were reproduced in deployed staging OpenAPI on 2 October 2026.
These regressions verify description fidelity, not regulatory certification.
"""
import re


from app.main import app


def _description():
    return app.openapi()["info"]["description"] or ""


_SUPERIORITY = re.compile(
    r"clinically (proven|validated)|proven to|outperform|best[- ]in[- ]class"
    r"|\d+\s?%\s?(faster|better|more|fewer|less)|reduces?\s+\w[\w ]{0,20}\s+by\s+\d+",
    re.IGNORECASE,
)

_REGULATORY = re.compile(
    r"HIPAA|21 CFR|FDA[- ](cleared|approved|compliant)|CE[- ]mark|ISO 13485"
    r"|ISO 27001|IEC 62304|MDR Annex|medical device",
    re.IGNORECASE,
)


def test_the_api_claims_no_efficacy_it_has_not_measured():
    """The hard discipline, and the product keeps it.

    Y[3] and Y[4] grade the performance and economics that ARE measured; this
    asserts none of it is restated as a benefit claim in the product's own
    metadata, where it would be a marketing statement rather than a result.
    """
    found = _SUPERIORITY.findall(_description())
    assert found == [], f"the API description makes an efficacy claim: {found}"


def test_the_determination_is_written_down_and_says_not_a_device():
    """The artifact that makes the rest of this tractable.

    A product that has decided it is non-device CDS and recorded WHY can defend
    that position to a regulator. One that has never written it down cannot.
    This asserts the determination exists, names both frameworks it was made
    under, and still says what it said.
    """
    from app.services.rehab.regulatory_compliance_mapper import FRAMEWORKS

    assert {"FDA_CDS_2026", "EU_MDR_2017_745"} <= set(FRAMEWORKS)
    assert FRAMEWORKS["FDA_CDS_2026"]["classification"] == "Non-device CDS"
    assert "Not classified as medical device" in FRAMEWORKS["EU_MDR_2017_745"]["classification"]
    criteria = FRAMEWORKS["FDA_CDS_2026"]["criteria"]
    assert "clinician_in_the_loop" in criteria and "not_intended_to_replace_clinical_judgment" in criteria


def test_the_self_assessment_is_a_constant_not_a_measurement():
    """Recorded honestly, because the determination's evidence is hardcoded.

    Every criterion in `uzcure_compliance` is the literal True. Some of them are
    independently proven elsewhere in this suite — clinician-in-the-loop is real
    and enforced at plan approval — but the mapper asserts rather than derives,
    so a change that broke one would leave this file still reporting compliance.
    Pinned as a description of what the artifact is, so nobody mistakes it for a
    conformity assessment.
    """
    from app.services.rehab.regulatory_compliance_mapper import FRAMEWORKS

    assessed = FRAMEWORKS["FDA_CDS_2026"]["uzcure_compliance"]
    assert set(assessed.values()) == {True}, "if this ever varies, the mapper started measuring"


def test_the_api_claims_no_regulatory_status_it_cannot_evidence():
    found = _REGULATORY.findall(_description())
    assert found == [], f"the API description asserts regulatory status: {found}"


def test_the_api_describes_the_pipeline_it_actually_runs():
    """A stale architecture claim is the cheapest kind of wrong documentation
    and the most misleading to an integrator sizing the system.

    §0 proves the shape at runtime: three logical semantic calls, and NOTHING
    under app/ imports an incumbent staged module.
    """
    description = _description()
    assert "8-stage" not in description and "16-stage" not in description, (
        "the description names a pipeline the product does not run"
    )


def test_description_names_three_logical_stages_and_four_languages():
    description = _description()
    assert "Three logical model stages" in description
    assert "Physical provider requests" in description
    for language in ("English", "Russian", "Uzbek Latin", "Uzbek Cyrillic"):
        assert language in description
    assert "exact revision" in description
