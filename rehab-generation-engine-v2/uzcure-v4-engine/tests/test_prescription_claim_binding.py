"""Guard source-limited quantities without suppressing independent clinical metrics."""
import pytest

from uzcure_v4.prescription_authority import authored_dimension_violations, prescribing_row


def marked(domain, status, scope, paths):
    return {"clinical_profile": {"withheld_numeric_authority": {
        domain: {"status": status, "scope": scope, "source_paths": paths}}}}


HOLD = marked("hold_numeric", "withheld_contradicted_numeric_hold_bounds",
              "dimension_only_hold_authority", ["default_hold"])
EXERTION = marked("intensity_exertion", "withheld_unverified_generated_numeric_rpe",
                  "dimension_only_exertion_scale", [
                      "dosage_ranges.rpe_min", "dosage_ranges.rpe_max",
                      "clinical_profile.fitt_vp.intensity.rpe_max",
                      "clinical_profile.fitt_vp.intensity.perceived_exertion",
                      "clinical_profile.fitt_vp.dosage_descriptions"])


@pytest.mark.parametrize("row,exercise,reject", [
    (HOLD, {"hold_seconds": 1}, True),
    (HOLD, {"note": "Hold for 1 second at full extension."}, True),
    (HOLD, {"adaptation": "Use a 1–2 second hold."}, True),
    (HOLD, {"note": "Rest for 30 seconds between sets."}, False),
    (EXERTION, {"intensity": "Borg 8-10"}, True),
    (EXERTION, {"intensity": "CR-10 target 3"}, True),
    (EXERTION, {"note": "3/10 perceived exertion"}, True),
    (EXERTION, {"note": "Monitor RPE and keep heart rate below 110 bpm."}, False),
    (EXERTION, {"intensity": "Gentle effort"}, False),
    (EXERTION, {"intensity": "60% HRmax"}, False),
    (EXERTION, {"intensity": "65.5% HRmax"}, False),
    (EXERTION, {"intensity": "50.5 W"}, False),
    (EXERTION, {"note": "Borg 0–10 scale"}, False),
    (EXERTION, {"note": "Use the Borg CR-10 scale to monitor symptoms."}, False),
    (EXERTION, {"note": "Use the RPE 0–10 scale to monitor symptoms."}, False),
    (EXERTION, {"note": "Use the RPE 0–10 scale target 3."}, True),
    (EXERTION, {"note": "Use RPE0-10 scale; target 3."}, True),
    (EXERTION, {"intensity": "Target 3"}, True),
    (EXERTION, {"note": "Use RPE0-10 scale; heart rate target 110 bpm."}, False),
    (EXERTION, {"note": "Use RPE0-10 scale; target 3 sets."}, False),
    (EXERTION, {"intensity": "Borg6–20 scale"}, False),
    (EXERTION, {"note": "RPE0–10 3"}, True),
    ({}, {"intensity": 3}, True),
    ({}, {"intensity": "Borg 8-10"}, False),
    ({}, {"hold_seconds": 3}, False),
])
def test_tasks_and_quantities_stay_bound_to_their_own_dimension(row, exercise, reject):
    assert bool(authored_dimension_violations(row, exercise)) is reject


@pytest.mark.parametrize('label', ['target', 'cap', 'limit', 'max', 'maximum', 'level', 'score', 'rating', 'around'])
def test_scale_context_carries_target_labels_across_clause_boundary(label):
    assert authored_dimension_violations(EXERTION, {'note': f'Use RPE 0–10 scale; {label} 3.'})
    assert not authored_dimension_violations(EXERTION, {'note': f'Use RPE 0–10 scale; {label} 3 sets.'})


@pytest.mark.parametrize("marker,remaining,source", [
    (["123"], ["91234"], "PubMed PMID:91234"),
    ("123", [], None),
])
def test_evidence_only_suppression_uses_complete_pmid_tokens(marker, remaining, source):
    row = {"clinical_profile": {}, "evidence_pmids": ["123", "91234"],
           "evidence_source": "PubMed PMID:91234",
           "evidence_provenance": {"withheld_direct_applicability_pmids": marker}}
    projected = prescribing_row(row)
    assert projected["evidence_pmids"] == remaining
    assert projected["evidence_source"] == source
    assert row["evidence_pmids"] == ["123", "91234"]
