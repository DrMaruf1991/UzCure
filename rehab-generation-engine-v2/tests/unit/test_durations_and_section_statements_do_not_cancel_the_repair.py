"""Two roots behind "repair skipped" and "NO_SUCH_LEAF" on staging (2026-09-29).

Staging job d406fb99 (deploy d378a64e, Uzbek Latin): the verifier returned
INSUFFICIENT_INFORMATION with `repairable: true` and an exact instruction
("state that the five-week duration is a proposed schedule requiring clinician
confirmation") for `phases.0.duration`, `phases.0.duration_days`,
`plan_metadata.total_duration_weeks` and `plan_metadata.total_duration_days`.
`needs_repair` classes INSUFFICIENT_INFORMATION as unrepairable whatever the
verifier said, so the four durations became "irreversible content refusals",
pruning them left phase 0 with no schedulable length, and the gate stopped the
run BEFORE the bounded repair that six other findings were waiting for.
Jobs 2f1369c6 and ca0ed57c failed the same way.

Staging job f4525464 (same deploy, English): the author filed one statement at
the bare section path `safety_alerts` while the server asks one
question per item (`safety_alerts.0` .. `.3`). The section statement
was submitted as its own claim, refused, and withheld as `repair:NO_SUCH_LEAF`
(53 jobs carry that reason; 42 of 47 recent author responses wrote the bare
section path, which the statement schema's own example invited). The plan-level
stop criteria were retired on 2026-10-01; the same per-item shape is pinned
here on `safety_alerts`, the list section that remains.

Under the three-call contract (owner, 2026-10-09) no repair is bought at all;
both roots keep their contract form: a section statement is asked per item and
never withheld as NO_SUCH_LEAF (the refused item alone is withheld), and an
instructed INSUFFICIENT_INFORMATION on the length goes to the doctor, never to
a repair and never pruned. The repair gate still records which refusals the
verifier called repairable, with the programme length kept out of that list.

These tests run on the offline bench: no provider, PubMed or database call.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import (
    CandidatePipeline,
    with_plan_leaf_claims,
)
from app.features.plan_generation.application.llm_functions import (
    GROUNDED_REHAB_PLAN_SCHEMA,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider

CASE = (
    "58-year-old man, nine days after right total knee arthroplasty. Flexion 0-85, "
    "extension lag 5 degrees, walking 60 metres with two crutches. Metformin, "
    "amlodipine, rivaroxaban day 9 of 14. Mild dizziness on standing."
)

ALERTS = [
    {"alert": "New chest pain or new shortness of breath", "detail": "Stop during or after exercise."},
    {"alert": "New calf swelling", "detail": "Stop the session."},
    {"alert": "New wound drainage or a newly measured fever", "detail": "Stop the session."},
]

# Since the timeline is grounded once, the one duration claim the verifier is
# asked about is the programme total; the day counts are derived structure.
DURATION_PATHS = ("plan_metadata.total_duration_weeks",)


def _pipeline(provider) -> CandidatePipeline:
    return CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )


def _run(provider, steps: list[str] | None = None):
    async def report(step: str) -> None:
        if steps is not None:
            steps.append(step)

    return asyncio.run(
        _pipeline(provider).run(
            case_text=CASE, target_language="en", source_ids=["src-1", "src-2"], report_progress=report
        )
    )


@pytest.fixture
def hooks(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    return dict(candidate_hooks.HOOKS)


def _echo_replace(req, value):
    """A repair that replaces each rejected leaf with its own authored value."""
    value = candidate_hooks.repair(req, value)
    claims = json.loads(req.user_message or "{}").get("claims") or []
    patches = []
    for claim in claims:
        text = str(claim.get("text") or "")
        marker = "Plan leaf as authored: "
        if text.startswith(marker):
            patches.append(
                {
                    "claim_path": claim["claim_path"],
                    "action": "REPLACE",
                    "plan_value_json": text[len(marker) :],
                    "preserved_reason_codes": [],
                }
            )
        else:
            patches.append(
                {
                    "claim_path": claim["claim_path"],
                    "action": "REPLACE",
                    "text": text,
                    "provenance": claim.get("provenance") or {},
                    "preserved_reason_codes": [],
                }
            )
    value["patches"] = patches
    return value


def _author_with_section_statement(req, value):
    """The shape staging authors produce: a multi-item list section, a statement
    filed at the bare section path, and explicit phase lengths."""
    value = candidate_hooks.author(req, value)
    plan = value["plan"]
    plan["safety_alerts"] = [dict(alert) for alert in ALERTS]
    plan["phases"][0]["duration"] = "weeks 1-8"
    plan["phases"][0]["duration_days"] = 56
    facts = candidate_hooks._supplied_ids(req)
    value["statements"].append(
        {
            "claim_path": "safety_alerts",
            "text": "The case history reports no calf swelling at assessment; a new swelling stops the session.",
            "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": facts[0]},
            "support_state": "SUPPORTED",
        }
    )
    return value


def _asked(req) -> list[str]:
    """The claim paths the server put to the verifier in this request."""
    return [str(c.get("claim_path")) for c in json.loads(req.user_message or "{}").get("claims") or []]


# ── root 1: a section statement is support for its items, not a question of its own ──


def test_a_section_statement_supports_each_item_and_is_not_its_own_question():
    plan = candidate_hooks.delivered_plan(["BENCH-EX-0001"])
    plan["safety_alerts"] = [dict(alert) for alert in ALERTS]
    statements = [
        {
            "claim_path": "safety_alerts",
            "text": "No calf swelling was reported at assessment; new swelling stops the session.",
            "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "fact-10"},
            "support_state": "SUPPORTED",
        }
    ]
    out = with_plan_leaf_claims(statements, plan)
    paths = [str(s.get("claim_path")) for s in out]
    assert "safety_alerts" not in paths, (
        "the server asks per item; the bare section is nobody's question and was "
        "refused as repair:NO_SUCH_LEAF on staging"
    )
    for index in range(len(ALERTS)):
        leaf = next(s for s in out if s["claim_path"] == f"safety_alerts.{index}")
        assert any("calf swelling" in row["text"] for row in leaf["support"]), (
            f"safety_alerts.{index} lost the author's support"
        )


def test_a_single_item_section_statement_still_folds_into_its_one_leaf():
    plan = candidate_hooks.delivered_plan(["BENCH-EX-0001"])
    assert len(plan["safety_alerts"]) == 1
    statements = [
        {
            "claim_path": "safety_alerts",
            "text": "one sentence about the one alert",
            "provenance": {"channel": "PATIENT_FACT", "patient_fact_id": "fact-10"},
            "support_state": "SUPPORTED",
        }
    ]
    out = with_plan_leaf_claims(statements, plan)
    leaf = [s for s in out if s["claim_path"] == "safety_alerts"]
    assert len(leaf) == 1 and leaf[0].get("server_leaf")
    assert any("one sentence" in row["text"] for row in leaf[0]["support"])


def test_the_statement_schema_asks_for_an_item_path_not_the_bare_list():
    desc = GROUNDED_REHAB_PLAN_SCHEMA["properties"]["statements"]["items"]["properties"]["claim_path"][
        "description"
    ]
    assert "'safety_alerts'" not in desc, "the example that invited 42 section-level statements"
    assert "safety_alerts.0" in desc


def test_a_section_statement_is_never_withheld_as_no_such_leaf(hooks):
    rounds = {"n": 0, "asked": []}

    def refuse_section(req, value):
        value = candidate_hooks.verify(req, value)
        rounds["n"] += 1
        rounds["asked"] = _asked(req)
        for row in value["verdicts"]:
            if row["claim_path"] in {"safety_alerts", "safety_alerts.1"}:
                row.update(
                    verdict="UNSUPPORTED",
                    repairable=True,
                    reason_codes=["SAFETY_ACTION_NOT_ENTAILED_BY_BASELINE_FACT"],
                    repair_instruction="Limit the statement to the documented absence.",
                )
        return value

    provider = SchemaDrivenProvider(
        hooks={
            **hooks,
            "author_grounded_rehabilitation_plan": _author_with_section_statement,
            "verify_complete_artifact": refuse_section,
        }
    )
    outcome = _run(provider)
    assert rounds["n"] == 1
    assert "safety_alerts.1" in rounds["asked"], "the per-item questions were asked"
    assert "safety_alerts" not in rounds["asked"], "the bare section was asked as a claim"
    assert "repair:NO_SUCH_LEAF" not in set(outcome.withheld_reasons.values()), outcome.withheld_reasons
    assert not any(f.get("kind") == "unrepairable_claims_withheld" for f in outcome.findings), outcome.findings
    assert "safety_alerts.1" in outcome.withheld_paths and outcome.repaired_paths == []
    assert outcome.disposition == "PROCEED", outcome.findings


# ── root 2: an instructed INSUFFICIENT_INFORMATION on a duration goes to the doctor ──


def _refuse_durations_once():
    rounds = {"n": 0}

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        rounds["n"] += 1
        for row in value["verdicts"]:
            if row["claim_path"] in DURATION_PATHS:
                row.update(
                    verdict="INSUFFICIENT_INFORMATION",
                    repairable=True,
                    reason_codes=["POPULATION_APPLICABILITY_UNCERTAIN"],
                    repair_instruction=(
                        "State that the eight-week duration is a proposed schedule requiring "
                        "clinician confirmation, or provide applicable evidence."
                    ),
                )
            elif row["claim_path"] == "safety_alerts.0":
                row.update(
                    verdict="UNSUPPORTED",
                    repairable=True,
                    reason_codes=["NO_RETRIEVED_EVIDENCE_FOR_ESCALATION_ACTIONS"],
                    repair_instruction="Limit this action to criteria supported by supplied facts.",
                )
        return value

    return verify


def test_an_instructed_insufficient_duration_goes_to_the_doctor_not_to_a_paid_repair(hooks):
    """d406fb99 failed because the refused durations were PRUNED. The timeline is
    never pruned now: the authored length is delivered and the doctor confirms it
    (TIMELINE_AWAITING_DOCTOR), so the job proceeds. A repair could not change that
    delivered state (deployed staging since 2026-09-29: 9 timeline repairs, 0
    verified timelines; live job 2403fc0e paid $0.072 for an ABSTAIN), so it is
    not bought for the length."""
    provider = SchemaDrivenProvider(
        hooks={
            **hooks,
            "author_grounded_rehabilitation_plan": _author_with_section_statement,
            "verify_complete_artifact": _refuse_durations_once(),
        }
    )
    steps: list[str] = []
    outcome = _run(provider, steps)
    gate = next(g for g in outcome.gates if g.get("gate") == "repair")
    # The other instructed refusal (safety_alerts.0) is classified repairable and
    # withheld; the length is never among the repair's targets.
    assert gate["decision"] == "skipped" and gate["repairable"] == ["safety_alerts.0"], gate
    assert gate["reason"] == "Exactly three paid calls: rejected claims are withheld for the doctor, never repaired."
    assert not set(DURATION_PATHS) & set(gate["repairable"]), gate
    assert "repair_rejected_artifact_paths" not in steps and "recheck_repaired_artifact_paths" not in steps
    assert "safety_alerts.0" in outcome.withheld_paths
    assert not set(DURATION_PATHS) & set(outcome.repaired_paths), outcome.repaired_paths
    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.artifact["plan"]["phases"][0]["duration_days"] == 56
    assert outcome.artifact["timeline"]["state"] == "AWAITING_DOCTOR"


def test_a_duration_the_verifier_marks_unrepairable_awaits_the_doctor(hooks):
    """The verifier's own judgment stands: no instruction, no repair. The
    programme length is not pruned either: it is delivered for the doctor to
    confirm, and the job does not fail on it."""

    def refuse_flat(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] in DURATION_PATHS:
                row.update(verdict="INSUFFICIENT_INFORMATION", repairable=False, repair_instruction="")
        return value

    provider = SchemaDrivenProvider(
        hooks={
            **hooks,
            "author_grounded_rehabilitation_plan": _author_with_section_statement,
            "verify_complete_artifact": refuse_flat,
            "repair_rejected_artifact_paths": _echo_replace,
        }
    )
    outcome = _run(provider)
    assert outcome.repair_used is False, "no instruction: nothing a bounded repair could act on"
    assert not (set(DURATION_PATHS) & set(outcome.repaired_paths))
    assert not (set(DURATION_PATHS) & set(outcome.withheld_paths)), "kept for the doctor"
    assert outcome.disposition == "PROCEED"
    assert outcome.artifact["timeline"]["state"] == "AWAITING_DOCTOR"
    assert outcome.artifact["timeline"]["reasons"][DURATION_PATHS[0]] == "verify:INSUFFICIENT_INFORMATION"
