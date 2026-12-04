"""Public provenance follows independently verified content through actual pruning."""

import json

from app.features.plan_generation.domain.entities import GeneratedPlan
from app.features.plan_generation.application.candidate_pipeline import artifact_signature
from tests.unit.test_candidate_three_stage_pipeline import _run
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider

KEPT = "The retained second alert must keep its own evidence after the first is removed."


def test_retained_verified_statement_projects_to_its_delivered_index(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 3)
    chosen_pmid = []

    def author(req, value):
        value = candidate_hooks.author(req, value)
        pack = json.loads(req.user_message)["evidence"]
        chosen_pmid.append(str(pack[0]["pmid"]))
        value["plan"]["safety_alerts"] = [
            {"alert": "Rejected alert", "detail": "This assertion is rejected by verification."},
            {"alert": "Retained alert", "detail": KEPT},
        ]
        value["statements"].append(
            {
                "claim_path": "safety_alerts.1",
                "text": KEPT,
                "provenance": {"channel": "GENERAL_EVIDENCE", "pmid": chosen_pmid[0]},
                "support_state": "SUPPORTED",
            }
        )
        return value

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] == "safety_alerts.1":
                row["source_ids"] = [chosen_pmid[0]]
            if row["claim_path"] == "safety_alerts.0":
                row.update(
                    verdict="UNSUPPORTED", reason_codes=["CLAIM_NOT_SUPPORTED"], repairable=False
                )
        return value

    outcome = _run(
        SchemaDrivenProvider(
            hooks={
                **candidate_hooks.HOOKS,
                "author_grounded_rehabilitation_plan": author,
                "verify_complete_artifact": verify,
            }
        )
    )
    assert outcome.disposition == "PROCEED", outcome.findings
    artifact = outcome.artifact
    plan = GeneratedPlan.model_validate(artifact["plan"]).model_dump(mode="json")
    assert len(plan["safety_alerts"]) == 1
    assert plan["safety_alerts"][0]["detail"] == KEPT
    assert any(
        row["claim_path"] == "safety_alerts.1" and row["verdict"] == "SUPPORTED"
        for row in artifact["verdicts"]
    )
    assert chosen_pmid[0] in {row["pmid"] for row in artifact["evidence_pack"]}
    leaf = next(row for row in artifact["statements"] if row["claim_path"] == "safety_alerts.1")
    assert any(row["provenance"].get("pmid") == chosen_pmid[0] for row in leaf["support"])
    assert artifact_signature(artifact) == artifact["artifact_signature"]
    evidence = plan["claim_provenance"]
    # Public evidence follows the retained content, not its authored index.
    assert any(
        row["claim_path"] == "safety_alerts.0"
        and KEPT in row["claim_text"]
        and chosen_pmid[0] in row["evidence_pmids"]
        for row in evidence
    ), {
        "public_claims": evidence,
        "retained_original_path": "safety_alerts.1",
        "delivered_path": "safety_alerts.0",
    }
    assert all("Rejected alert" not in row["claim_text"] for row in evidence)
