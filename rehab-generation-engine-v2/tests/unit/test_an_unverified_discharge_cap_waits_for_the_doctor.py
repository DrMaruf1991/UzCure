"""The discharge cap is delivered as authored when unverified, and approval waits for the doctor.

Independent audit (Fable, D5, 2026-10-09): plan_metadata.post_discharge_cap_weeks
is a required integer with no neutral value (plan_body.DELIVERED_UNVERIFIED_LEAVES),
so a refused cap is kept as authored. Only a DOCTOR_ATTENTION finding named it,
and approval required no decision on it: a schedule bounded by a value nothing
verified and nobody confirmed could be approved. It now joins the timeline record
it bounds, and TIMELINE_UNCONFIRMED holds approval until the doctor confirms it.
"""

from __future__ import annotations

import asyncio

from app.features.plan_generation.application.approval_use_case import timeline_awaiting_doctor
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_clinical_attacks import CASE, _pipeline, hooks  # noqa: F401 (fixture)

CAP = "plan_metadata.post_discharge_cap_weeks"


def _run(hooks, verdict_for_cap):  # noqa: F811
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row.get("claim_path") == CAP:
                row["verdict"] = verdict_for_cap
        return value

    provider = SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": verify})
    return asyncio.run(_pipeline(provider).run(case_text=CASE, target_language="en",
                                               source_ids=["src-1", "src-2"]))


def test_a_refused_cap_is_kept_and_gated(hooks):  # noqa: F811
    outcome = _run(hooks, "UNSUPPORTED")
    assert outcome.disposition == "PROCEED", (outcome.disposition, outcome.failure)
    timeline = outcome.artifact["timeline"]
    assert timeline["state"] == "AWAITING_DOCTOR" and CAP in timeline["reasons"]
    assert CAP in timeline_awaiting_doctor({**outcome.artifact["plan"], "__meta": {"artifact": outcome.artifact}})


def test_a_supported_cap_adds_no_gate(hooks):  # noqa: F811
    outcome = _run(hooks, "SUPPORTED")
    assert CAP not in (outcome.artifact["timeline"].get("reasons") or {})

