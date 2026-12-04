"""Existing signed jobs use stored final classifications, never path/wording guesses."""
import copy

import pytest

from app.features.plan_generation.api.routes import operator_free_result
from app.features.plan_generation.application.review_localization import localized_review_result
from tests.unit.test_withholding_disclosure_keeps_statement_and_content_apart import TEXT

STATEMENT = "statements.legacy"
CONTENT = "safety_alerts.0"
STATEMENT_KEY = "finding.UNVERIFIED_STATEMENTS_WITHHELD"


def _stored():
    safety = {"withheld_paths": [CONTENT, STATEMENT], "withheld_statement_paths": [STATEMENT],
              "gates": [{"gate": "content_authority", "decision": "applied",
                         "withheld_content_paths": [CONTENT], "withheld_statement_paths": [STATEMENT]}]}
    rows = [{"finding_id": "legacy-" + str(index), "code": "UNVERIFIED_CLAIMS_WITHHELD",
             "claim_path": path, "message_key": "finding.UNVERIFIED_CLAIMS_WITHHELD",
             "detail": "Old diagnostic", "outcome": "PROCEED", "gate": "record",
             "concern": "verification"} for index, path in enumerate([CONTENT, STATEMENT])]
    return {"output_language": "en", "findings": rows,
            "__meta": {"safety": safety, "routing": {"private_operator_marker": "hidden"},
                       "artifact": {"artifact_signature": "unchanged-signed-master"}}}


@pytest.mark.parametrize("language", TEXT)
def test_public_read_rewords_only_the_authoritative_statement_and_keeps_signed_identity(language):
    stored = _stored()
    before = copy.deepcopy(stored)
    public = operator_free_result(stored, language)
    statement = next(row for row in public["findings"] if row["claim_path"] == STATEMENT)
    content = next(row for row in public["findings"] if row["claim_path"] == CONTENT)
    assert statement["message_key"] == STATEMENT_KEY and statement["detail"] == TEXT[language]
    assert content["message_key"] == "finding.UNVERIFIED_CLAIMS_WITHHELD"
    for original, read in zip(stored["findings"], public["findings"]):
        assert all(read[key] == original[key] for key in
                   ("finding_id", "code", "claim_path", "gate", "concern", "outcome"))
    assert stored == before
    assert "routing" not in public["__meta"] and "artifact_signature" not in str(public)


def test_prefiltered_public_result_uses_trusted_metadata_without_copying_it():
    stored = _stored()
    public = {"output_language": "en", "findings": copy.deepcopy(stored["findings"])}
    before = copy.deepcopy(public)
    result = localized_review_result(public, "ru", source_result=stored)
    assert result["findings"][1]["message_key"] == STATEMENT_KEY
    assert result["findings"][1]["detail"] == TEXT["ru"]
    assert "__meta" not in result and public == before


@pytest.mark.parametrize("defect", ["absent_meta", "absent_gate", "absent_statement_list", "absent_union",
    "overlapping_paths", "different_statement_lists", "incomplete_union", "extra_union",
    "ambiguous_gate", "not_applied", "non_list_paths"])
def test_absent_or_conflicting_classification_never_infers_statement_scope(defect):
    stored = _stored()
    safety = stored["__meta"]["safety"]
    gate = safety["gates"][0]
    if defect == "absent_meta": stored.pop("__meta")
    elif defect == "absent_gate": safety.pop("gates")
    elif defect == "absent_statement_list": safety.pop("withheld_statement_paths")
    elif defect == "absent_union": safety.pop("withheld_paths")
    elif defect == "overlapping_paths": gate["withheld_content_paths"].append(STATEMENT)
    elif defect == "different_statement_lists": gate["withheld_statement_paths"] = []
    elif defect == "incomplete_union": safety["withheld_paths"] = [CONTENT]
    elif defect == "extra_union": safety["withheld_paths"].append("statements.unclassified")
    elif defect == "ambiguous_gate": safety["gates"].append(copy.deepcopy(gate))
    elif defect == "not_applied": gate["decision"] = "pending"
    else: gate["withheld_statement_paths"] = STATEMENT
    before = copy.deepcopy(stored)
    row = operator_free_result(stored, "en")["findings"][1]
    assert row["message_key"] == "finding.UNVERIFIED_CLAIMS_WITHHELD"
    assert "withheld from the plan" in row["detail"]
    assert stored == before
