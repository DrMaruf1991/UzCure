"""A server-owned presentation ID is not a clinical edit."""

import json
from copy import deepcopy

import pytest

from app.features.plan_generation.application.claim_provenance_projection import (
    preserve_unchanged_claim_provenance,
)
from app.features.plan_generation.application.plan_edit_history import plan_changes
from app.features.plan_generation.domain.findings import annotate_findings


def plan():
    value = {
        "safety_alerts": [
            {"alert": f"Alert {i}", "detail": f"Exact clinical detail {i}"} for i in range(4)
        ]
    }
    value.update({f"field_{i}": f"Exact other claim {i}" for i in range(11)})
    value["claim_provenance"] = [
        {
            "claim_path": f"safety_alerts.{i}",
            "claim_text": json.dumps(row, ensure_ascii=False, sort_keys=True),
            "evidence_pmids": [str(100 + i)],
            "grounding_source": "external_evidence",
            "applicability": "uncertain",
            "conflict_status": "unchecked",
            "freshness_status": "unknown",
        }
        for i, row in enumerate(value["safety_alerts"])
    ] + [{"claim_path": f"field_{i}", "claim_text": value[f"field_{i}"]} for i in range(11)]
    return value


@pytest.mark.parametrize("unrelated_edit", [False, True])
def test_server_projection_roundtrip_retains_all_fifteen_claims(unrelated_edit):
    stored = plan()
    edited = annotate_findings(deepcopy(stored))
    if unrelated_edit:
        edited["goals"] = [{"goal": "Doctor's new goal"}]
    preserve_unchanged_claim_provenance(stored, edited)
    assert len(edited["claim_provenance"]) == 15
    assert edited["claim_provenance"] == stored["claim_provenance"]
    # The first saved edit now carries presentation IDs; the next edit must work too.
    later = annotate_findings(deepcopy(edited))
    preserve_unchanged_claim_provenance(edited, later)
    assert later["claim_provenance"] == stored["claim_provenance"]


def test_server_projection_alone_is_not_attributed_to_the_doctor():
    stored = plan()
    assert plan_changes(stored, annotate_findings(deepcopy(stored))) == []


def test_actual_clinical_change_is_attributed_without_derived_id_noise():
    stored = plan()
    edited = deepcopy(stored)
    edited["safety_alerts"][0]["detail"] = "Doctor corrected clinical detail"
    edited = annotate_findings(edited)
    assert plan_changes(stored, edited) == [
        {
            "op": "change",
            "path": "safety_alerts.0.detail",
            "before": "Exact clinical detail 0",
            "after": "Doctor corrected clinical detail",
        }
    ]


@pytest.mark.parametrize(
    "change",
    [
        "alert",
        "detail",
        "dose",
        "exercise_id",
        "reorder",
        "nested_finding_id",
        "invalid_presentation_id",
    ],
)
def test_real_clinical_identity_order_and_unknown_fields_still_invalidate(change):
    stored = plan()
    edited = annotate_findings(deepcopy(stored))
    if change == "reorder":
        edited["safety_alerts"].reverse()
    elif change == "nested_finding_id":
        edited["safety_alerts"][0]["nested"] = {"finding_id": "clinical-not-presentation"}
    elif change == "invalid_presentation_id":
        edited["safety_alerts"][0]["finding_id"] = "forged"
    else:
        edited["safety_alerts"][0][change] = "Changed clinical value"
    preserve_unchanged_claim_provenance(stored, edited)
    assert len(edited["claim_provenance"]) == 11
    assert not any(r["claim_path"].startswith("safety_alerts") for r in edited["claim_provenance"])


def test_finding_id_elsewhere_is_not_ignored():
    stored = {"other": {"finding_id": "original"}}
    stored["claim_provenance"] = [
        {"claim_path": "other", "claim_text": json.dumps(stored["other"], sort_keys=True)}
    ]
    edited = deepcopy(stored)
    edited["other"]["finding_id"] = "changed"
    preserve_unchanged_claim_provenance(stored, edited)
    assert edited["claim_provenance"] == []


def test_real_edit_use_case_keeps_server_provenance_and_actor_audit():
    from tests.unit.test_candidate_delivery_path_edit import _edit, _plan

    stored = _plan(safety_alerts=plan()["safety_alerts"])
    stored["claim_provenance"] = plan()["claim_provenance"][:4]
    edited = annotate_findings(deepcopy(stored))
    edited["plan_metadata"]["diagnosis_short"] = "Doctor's clarified diagnosis"
    written = _edit(stored, edited)
    assert written["claim_provenance"] == stored["claim_provenance"]
    assert written["plan_metadata"]["diagnosis_short"] == "Doctor's clarified diagnosis"
    assert written["__meta"]["edit_history"][-1]["doctor_id"] == 9
    assert written["__meta"]["edit_history"][-1]["revision"] == 1
