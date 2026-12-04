"""Accepted facts carry ids the author can cite, and a bad citation never
withholds the server's own question about a leaf.

Staging chain 3ada86e1 -> 3929261c (golden case 1, 2026-09-05): 33 to 64
statements withheld at admission each round because the author cited
patient_fact_ids the assessment never had (its facts carried only a
source_id), and the exercise leaves inherited those citations and were
withheld with them, leaving every exercise "uncovered".
"""
from __future__ import annotations

import json

from app.features.plan_generation.application.candidate_pipeline import assign_fact_ids
from tests.bench import candidate_hooks as h
from tests.unit.test_codex_candidate_findings_wave2_2026_09_05 import run


def test_assign_fact_ids_is_stable_and_idempotent():
    assessment = {"facts": [{"category": "diagnosis"}, {"category": "medication", "fact_id": "kept"}]}
    assert assign_fact_ids(assessment) == ["fact-01", "kept"]
    assert assign_fact_ids(assessment) == ["fact-01", "kept"]


def test_the_author_sees_fact_ids_and_a_statement_citing_one_is_admitted():
    def author(req, v):
        v = h.author(req, v)
        payload = json.loads(req.user_message or "{}")
        ids = [f.get("fact_id") for f in payload.get("accepted_facts") or []]
        assert ids and all(ids), "the author was not shown fact ids"
        v["statements"][0]["provenance"] = {"channel": "PATIENT_FACT", "patient_fact_id": ids[0]}
        v["statements"][0]["claim_path"] = "statements.0"
        return v

    o, _ = run(author=author)
    assert o.disposition == "PROCEED", (o.failure, o.findings[:2])
    assert "statements.0" not in o.withheld_paths


def test_an_invalid_author_citation_costs_the_statement_not_the_leaf():
    def author(req, v):
        v = h.author(req, v)
        # The author's own statement AT the exercise leaf cites an invented fact.
        v["statements"].append(
            {
                "claim_path": "phases.0.exercises.0",
                "text": "this exercise suits the patient",
                "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "INVENTED"},
                "support_state": "SUPPORTED",
            }
        )
        return v

    o, p = run(author=author)
    assert o.disposition == "PROCEED", (o.failure, o.findings[:2])
    verify_claims = []
    for r in p.requests:
        if r.generation_stage == "verify_complete_artifact":
            verify_claims.extend(json.loads(r.user_message).get("claims") or [])
    leaf = next(c for c in verify_claims if c["claim_path"] == "phases.0.exercises.0")
    assert leaf.get("server_leaf") is True
    # The leaf's provenance is the server's: a referenced leaf carries none on
    # the wire (`server_leaf: true` says so), an inline one carries the
    # server's. Never the author's invented citation.
    assert leaf.get("provenance", {"channel": "DERIVED_STRUCTURE"})["channel"] == "DERIVED_STRUCTURE"
    assert "INVENTED" not in json.dumps({k: v for k, v in leaf.items() if k != "support"})
    # The author's statement with the invented citation was refused at
    # admission and disclosed; it is not offered to the verifier as support,
    # and the exercise itself is still asked about and still delivered.
    assert "phases.0.exercises.0" in o.withheld_paths
    assert not any(s["provenance"].get("patient_fact_id") == "INVENTED" for s in leaf["support"])
    assert o.artifact["plan"]["phases"][0]["exercises"], "the leaf was pruned for an author citation"
