"""A postoperative question is not implicitly a stop-criteria question."""
import pytest
from app.features.plan_generation.application.candidate_pipeline import safety_query_ids


@pytest.mark.parametrize("domain", [
    "postoperative spine rehabilitation", "nonstop walking", "stopping rules",
    "safetyless", "unsafety", "stop2", "стопstop", "safetyтест",
])
def test_embedded_substrings_do_not_promote_a_query_to_safety(domain):
    assert safety_query_ids({"evidence_queries": [{"query_id": "q", "domain": domain}]}) == set()


@pytest.mark.parametrize("domain", [
    "safety_policy", "exercise safety and stop criteria", "STOP-criteria",
    "patient_safety", "stop/criteria", "(safety)", "Safety", "stop",
])
def test_existing_explicit_safety_labels_keep_their_uncited_evidence(domain):
    assert safety_query_ids({"evidence_queries": [{"query_id": "q", "domain": domain}]}) == {"q"}


def test_explicit_safety_need_kind_remains_authoritative():
    assert safety_query_ids({"evidence_queries": [{
        "query_id": "q", "domain": "postoperative rehabilitation", "need_kind": "safety",
    }]}) == {"q"}


def test_no_query_identity_cannot_create_a_phantom_need():
    assert safety_query_ids({"evidence_queries": [{"domain": "safety"}]}) == set()
