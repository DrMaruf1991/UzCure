"""A registry row a safety statement cites is sent to the verifier.

`_verifier_candidates` trims the offered pool to the rows the plan uses. It
read the plan only; `_verifier_evidence` reads the plan AND the statements. A
safety statement whose provenance names a registry row no exercise uses
(a walking programme's own stop rule, staging 3f9cee6b / 12c8f1d8:
PULM_COPD_WALK_ENDURANCE_001) was therefore judged against a context that
did not hold the row, and refused as CITED_REGISTRY_ID_NOT_PRESENT_IN_
REGISTRY_CANDIDATES: 27 of 37 registry-family safety refusals in 72 h of
staging (2026-09-29) cited a row that was in the pool and never sent.
"""

from __future__ import annotations

from tests.unit.test_verifier_context_is_what_the_artifact_rests_on import (
    CANDIDATES,
    PLAN,
    _pipeline,
)

STATEMENTS = [
    {
        "claim_path": "safety_alerts.0",
        "text": "Stop the walking programme for the registry row's own stop rule.",
        "provenance": {"channel": "REGISTRY", "registry_id": "TKA_SIT_TO_STAND_001"},
        "support_state": "SUPPORTED",
    }
]


def test_a_row_cited_only_by_a_safety_statement_travels():
    rows, withheld = _pipeline()._verifier_candidates(CANDIDATES, PLAN, "en", STATEMENTS)
    ids = {row.get("registry_id") or row.get("id") for row in rows}
    assert "TKA_QUAD_SET_001" in ids, "the row the plan uses still travels"
    assert "TKA_SIT_TO_STAND_001" in ids, "the row the statement cites travels"
    assert "SHOULDER_PENDULUM_001" not in ids, "a row nobody cited does not"
    assert withheld == 1


def test_without_statements_the_plan_scan_is_unchanged():
    rows, withheld = _pipeline()._verifier_candidates(CANDIDATES, PLAN, "en")
    assert {row.get("registry_id") or row.get("id") for row in rows} == {"TKA_QUAD_SET_001"}
    assert withheld == 2


# ── end to end: the verifier's shared context holds the row ──


def test_the_verifier_sees_the_row_the_safety_statement_cites(monkeypatch):
    """The 3f9cee6b shape on the bench: the author binds one exercise to the
    first offered row and cites the SECOND offered row from a safety alert.
    The verifier's shared_context.registry_candidates must hold both."""
    import json

    from tests.bench import candidate_hooks
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _run

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    cited: dict[str, str] = {}
    seen: list[set[str]] = []

    def author(req, value):
        value = candidate_hooks.author(req, value)
        ids = candidate_hooks._ids(candidate_hooks._prompt(req), r"BENCH-EX-\d{4}")
        assert len(ids) >= 2
        cited["row"] = ids[1]
        value["statements"].append(
            {
                "claim_path": "safety_alerts.0",
                "text": "stop for the registry row's own stop rule",
                "provenance": {"channel": "REGISTRY", "registry_id": ids[1]},
                "support_state": "SUPPORTED",
            }
        )
        return value

    def verify(req, value):
        shared = json.loads(req.user_message or "{}").get("shared_context") or {}
        seen.append({str(r.get("registry_id") or r.get("id")) for r in shared.get("registry_candidates") or []})
        return candidate_hooks.verify(req, value)

    provider = SchemaDrivenProvider(
        hooks={**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author, "verify_complete_artifact": verify}
    )
    outcome = _run(provider)
    assert outcome.disposition == "PROCEED", outcome.findings
    assert seen and all(cited["row"] in ids for ids in seen), (cited, seen)
