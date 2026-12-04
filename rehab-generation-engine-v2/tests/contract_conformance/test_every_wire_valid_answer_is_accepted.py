"""PERMANENT GUARD: every answer a call's wire schema admits is accepted by the server.

See `harness.py` for the invariant and the generator. A server acceptance rule
added without its wire counterpart (or without per-item handling) makes a
wire-valid answer a technical stop or a silently incomplete plan, and this test
names it: the stage, the mutation, the disposition, the failure and the author
coverage.
"""

from __future__ import annotations

import json
import os
import re

import pytest

from tests.contract_conformance import harness as h


# GAPS FOUND AND LEFT OPEN BY DECISION, each with its owner. Strict: a listed gap must
# still reproduce; when its root is fixed the test fails until the entry is removed.
# `all_minimal` leaves these mutations out, so it still tests every other rule.
# Each entry: (label pattern, owner, (vendor, policy) runs) — runs None = every run; a set names
# the runs where the gap is known (it must reproduce on each of them and is not skipped elsewhere).
KNOWN_OPEN: dict[str, list[tuple[str, str, frozenset | None]]] = {
    # ASSESS: the model labels the DISPATCHED `case` field UNKNOWN_CLASSIFICATION, a value
    # the wire admits; the run stops (unknown_privacy_classification:
    # failure_policy.assess_model_output, after admission._quarantine_identifiers keeps
    # dispatched-field rows for the gate). A deliberate privacy stance (B2B d6,
    # test_a_stopped_run_says_where_it_stopped): changing it relaxes a privacy gate and
    # needs the owner's decision. No per-item form exists: the field is the whole case.
    "assess_patient_context": [
        (r'^enum field_classifications\.[*0]\.classification="UNKNOWN_CLASSIFICATION"$',
         "privacy gate on a dispatched field: owner decision", None),
    ],
    # AUTHOR: a proceed/caution plan with phases [] stops the run (validate_plan_body:
    # "a plan with no phase is not a plan"). The wire cannot say minItems 1: an
    # abstaining verdict must return [] ("do not fabricate phases",
    # GeneratedPlan.phases), and the coupling verdict <-> phases needs a plan-level
    # anyOf of two whole plan schemas (the AUTHOR schema doubled). Owner decision.
    "author_grounded_rehabilitation_plan": [
        (r"^empty plan\.phases$", "verdict<->phases coupling: plan-level anyOf (schema x2) or the stop", None),
    ],
    # VERIFY on Claude: the coupling "SUPPORTED with a gap state, or SUPPORTED with no source, only
    # on a server disclosure row (claim_path statements.disclosure_<id>)" is bound to the path by a
    # regex (recommendation_coverage.wire_coverage_schema). Claude's grammar refuses any `pattern`
    # (400 "Schema is too complex.", req_011Cg7kU4FLy9QDntZo6M7MA, 2026-10-17) and S8 forbids
    # enumerating paths, so on Claude's wire these rows are admitted on any path and the server
    # grades them (validate_states: a technical stop, never an accepted row; the model reads the
    # rule in the field's description). OpenAI's grammar carries the regex: no gap there; the
    # bench policy's verify batch produces no such combination (measured, candidate 27 gate).
    "verify_complete_artifact": [
        (r'^combo verdicts\.(\*|0) \{.*("requirement_state": "(?!SUPPORTED")|"source_ids": "<empty>").*"verdict": "SUPPORTED"\}$',
         "a path-bound branch coupling cannot ride a grammar without regexes; the server grades it (technical stop)",
         frozenset({("anthropic", "staging")})),
    ],
}


def _known(stage: str, vendor: str, policy: str, label: str) -> bool:
    return any(re.match(pattern, label) for pattern, _, runs in KNOWN_OPEN.get(stage, []) if runs is None or (vendor, policy) in runs)


@pytest.mark.parametrize("vendor", h.VENDORS)
@pytest.mark.parametrize("policy", h.POLICIES)
@pytest.mark.parametrize("stage", h.STAGES)
def test_every_wire_valid_answer_of_the_stage_is_accepted(stage, policy, vendor):
    results = list(h.sweep(stage, policy, vendor, skip=lambda label: _known(stage, vendor, policy, label)))
    ideal = results[0]
    assert ideal.label == "ideal" and not ideal.gap and not ideal.locales_incomplete, ideal
    judged = [r for r in results if r.wire_valid]
    assert len(judged) > 1, "the generator produced no wire-valid variant"
    gaps = [r for r in judged if r.gap]
    report = os.environ.get("CONFORMANCE_REPORT")
    if report:
        with open(report, "a", encoding="utf-8") as handle:
            for r in results:
                handle.write(json.dumps({
                    "policy": policy, "vendor": vendor, "stage": r.stage, "label": r.label, "wire_valid": r.wire_valid, "gap": r.gap,
                    "disposition": r.disposition, "failure": r.failure, "error": r.error,
                    "coverage": r.coverage, "states": r.states,
                    "locales_incomplete": r.locales_incomplete, "findings": r.findings,
                }, ensure_ascii=False, default=str) + "\n")
    known = [r for r in gaps if _known(stage, vendor, policy, r.label)]
    gaps = [r for r in gaps if not _known(stage, vendor, policy, r.label)]
    for pattern, owner, runs in KNOWN_OPEN.get(stage, []):
        if runs is not None and (vendor, policy) not in runs:
            continue
        assert any(re.match(pattern, r.label) for r in known), (
            f"KNOWN_OPEN {stage} {pattern!r} no longer reproduces on {vendor}/{policy}: remove it ({owner})")
    assert not gaps, "\n".join(
        f"{r.label}: disposition={r.disposition} failure={r.failure} error={r.error} "
        f"coverage={r.coverage} findings={r.findings}" for r in gaps)
