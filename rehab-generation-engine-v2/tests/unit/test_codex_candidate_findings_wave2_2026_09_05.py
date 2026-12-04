"""Codex's second wave (findings 2-10 of the full 2026-09-05 audit), as tests.

Every test here FAILED on b83bbb6 before the fix it names. They pin the
contract the mandate states: privacy before dispatch, membership for every
id a model can name, the whole schema validated, the COMPLETE artifact
verified leaf by leaf, repair bounded to what was rejected, re-verification
that cannot pass on silence, and an authored abstention that holds.

No test here makes a provider call.
"""
from __future__ import annotations

import pytest
from jsonschema import Draft202012Validator

from app.features.plan_generation.application.candidate_delivery import approve, may_deliver
from app.features.plan_generation.application.candidate_runner import (
    CandidateHeld,
    to_generation_outcome,
)
from app.features.plan_generation.application.llm_functions import (
    PATIENT_CONTEXT_ASSESSMENT_SCHEMA,
)
from tests.bench import candidate_hooks as h
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_refuteD_candidate_controls import _run
from tests.never_fail_support import no_authored_content

EX = "phases.0.exercises.0"
NAME = "Synthetic Alice Testperson"
STAGES = [
    "assess_patient_context",
    "author_grounded_rehabilitation_plan",
    "verify_complete_artifact",
    "repair_rejected_artifact_paths",
]


class Capture(SchemaDrivenProvider):
    async def call_with_tool(self, req):
        self.requests.append(req)
        return await super().call_with_tool(req)


@pytest.fixture(autouse=True)
def _few_statements(monkeypatch):
    monkeypatch.setattr(h, "AUTHORED_STATEMENT_COUNT", 6)


def run(assess=h.assess, author=h.author, verify=h.verify, repair=h.repair):
    p = Capture(hooks=dict(zip(STAGES, [assess, author, verify, repair])))
    p.requests = []
    o = _run(p, case_text=f"Patient name: {NAME}. Rehabilitation follow-up after knee surgery.")
    return o, p


def claim(path, text):
    return dict(
        claim_path=path,
        text=text,
        support_state="SUPPORTED",
        provenance=dict(channel="PATIENT_FACT", patient_fact_id="src-1"),
    )


def author_with(claims, reps=10, alert="Call the surgical team."):
    def author(req, v):
        v = h.author(req, v)
        v["statements"] = claims
        v["plan"]["phases"][0]["exercises"][0]["reps"] = reps
        v["plan"]["safety_alerts"] = [{"alert": alert, "detail": "Act on it the same day."}]
        return v

    return author


def reject_once(path, omit_recheck=False):
    rounds = {"n": 0}

    def verify(req, v):
        rounds["n"] += 1
        v = h.verify(req, v)
        if rounds["n"] == 1:
            for row in v["verdicts"]:
                if row["claim_path"] == path:
                    row.update(verdict="UNSUPPORTED", repairable=True)
        elif omit_recheck:
            v["verdicts"] = []
        return v

    return verify


def replace(path, text, provenance=None):
    def repair(req, v):
        v = h.repair(req, v)
        patch = dict(claim_path=path, action="REPLACE", text=text, preserved_reason_codes=[])
        if provenance:
            patch["provenance"] = provenance
        v["patches"] = [patch]
        return v

    return repair


def deliverable(o):
    a, approval = approve(o.artifact, doctor_id=7, approved_at="2026-09-05T00:00:00Z")
    return may_deliver(a, approval).permitted


# ── 2: identifiers are redacted BEFORE the case leaves ──────────────────────


def test_a_labelled_name_in_the_case_never_reaches_the_provider():
    o, p = run()
    assert p.requests, "the case must have been dispatched at all"
    for req in p.requests:
        assert NAME not in (req.user_message or ""), req.generation_stage
        assert NAME not in str(req.system or "")


# ── 3b: an unknown provenance channel is not a free pass ────────────────────


def test_a_statement_on_an_unknown_channel_is_withheld():
    def author(req, v):
        v = h.author(req, v)
        v["statements"][0]["provenance"] = {"channel": "CLINICIAN_FACT", "clinician_fact_id": "X"}
        return v

    o, _ = run(author=author)
    admitted = [
        s for s in ((o.artifact or {}).get("statements") or [])
        if (s.get("provenance") or {}).get("channel") == "CLINICIAN_FACT"
    ]
    assert admitted == []
    assert "statements.0" in o.withheld_paths


# ── 4: every id a model names is checked, and every alias it cites ──────────


def test_invented_ids_in_acute_findings_and_evidence_queries_hold_the_run():
    def assess(req, v):
        v = h.assess(req, v)
        v["acute_findings"][0]["source_ids"] = ["NEVER-SUPPLIED"]
        for q in v["evidence_queries"]:
            q["origin_ids"] = ["NEVER-SUPPLIED"]
        return v

    o, p = run(assess=assess)
    assert o.disposition != "PROCEED"
    assert len(p.requests) == 1, "layer 1 named ids nobody supplied; nothing else may run"


def test_an_invented_secondary_evidence_alias_is_withheld():
    def author(req, v):
        v = h.author(req, v)
        v["statements"][0]["provenance"]["evidence_id"] = "NEVER-RETRIEVED"
        return v

    o, _ = run(author=author)
    for s in (o.artifact or {}).get("statements") or []:
        assert (s.get("provenance") or {}).get("evidence_id") != "NEVER-RETRIEVED"


# ── 5: the schema is validated, not just its top-level keys ────────────────


def test_an_assessment_that_violates_the_schema_is_not_usable():
    errors: list[str] = []

    def assess(req, v):
        v = h.assess(req, v)
        v["contract_version"] = "wrong-contract"
        v["facts"][0].pop("presence")
        v["data_quality"] = None
        errors.extend(
            e.message for e in Draft202012Validator(PATIENT_CONTEXT_ASSESSMENT_SCHEMA).iter_errors(v)
        )
        return v

    o, p = run(assess=assess)
    assert errors, "the probe itself must be a real schema violation"
    assert o.disposition != "PROCEED"
    assert no_authored_content(o.artifact)
    assert len(p.requests) == 1


# ── 6: the verifier sees the whole plan, and every consequential leaf ───────


def test_the_verifier_is_shown_the_plan_body_and_every_exercise_leaf():
    o, p = run(
        author=author_with(
            [claim("phases", "Exercise may improve mobility.")],
            reps=999,
            alert="UNSEEN_SAFETY_ALERT",
        )
    )
    sent = "".join(
        (r.user_message or "") + str(r.system)
        for r in p.requests
        if r.generation_stage == STAGES[2]
    )
    assert "999" in sent, "the exercise dose never reached verification"
    assert "UNSEEN_SAFETY_ALERT" in sent, "the safety alert never reached verification"
    verdict_paths = {v["claim_path"] for v in ((o.artifact or {}).get("verdicts") or [])}
    if o.disposition == "PROCEED":
        assert EX in verdict_paths, "a parent-path verdict must not cover an unseen exercise"
        assert "safety_alerts" in verdict_paths


# ── 7: the plan the patient reads is the plan the verifier passed ───────────


def test_a_withheld_plan_leaf_does_not_survive_into_the_delivered_plan():
    w, _ = run(
        author=author_with(
            [claim(EX, "Exercise safely."), claim("safety_alerts", "Ignore emergency symptoms.")],
            alert="Ignore emergency symptoms.",
        ),
        verify=reject_once("safety_alerts"),
    )
    if w.artifact is not None:
        assert "Ignore emergency symptoms." not in str(w.artifact["plan"].get("safety_alerts"))
        assert not deliverable(w)
    else:
        assert w.disposition != "PROCEED"


def test_a_text_repair_cannot_stand_in_for_a_structured_plan_leaf():
    o, _ = run(
        author=author_with([claim(EX, "Perform 999 repetitions.")], reps=999),
        verify=reject_once(EX),
        repair=replace(EX, "Perform 5 repetitions."),
    )
    # A statement about reps was "fixed" in prose while the plan still said 999.
    # Either the leaf is gone from the plan, or the run holds — never both kept.
    if o.artifact is not None and o.disposition == "PROCEED":
        # The refused exercise may leave its phase empty for the doctor to
        # complete (ledger HX L-06); what must never survive is 999.
        delivered = o.artifact["plan"]["phases"][0]["exercises"]
        assert all(exercise.get("reps") != 999 for exercise in delivered)
    else:
        assert o.disposition != "PROCEED"


# ── 8: repair is bounded to what was rejected, and cites nothing new ────────


def test_the_repair_cannot_rewrite_an_accepted_claim_or_invent_a_registry_id():
    def repair(req, v):
        v = h.repair(req, v)
        v["patches"].append(
            dict(
                claim_path="statements.1",
                action="REPLACE",
                text="changed accepted claim",
                provenance=dict(channel="REGISTRY", registry_id="NEVER-OFFERED"),
                preserved_reason_codes=[],
            )
        )
        return v

    o, _ = run(verify=reject_once("statements.0"), repair=repair)
    for s in (o.artifact or {}).get("statements") or []:
        if s["claim_path"] == "statements.1":
            assert s["text"] != "changed accepted claim"
            assert (s.get("provenance") or {}).get("registry_id") != "NEVER-OFFERED"


# ── 9: an empty re-verification does not erase a rejection ──────────────────


def test_a_silent_recheck_after_repair_holds_rather_than_passes():
    o, _ = run(
        author=author_with(
            [claim(EX, "Exercise safely."), claim("safety_alerts", "An unsupported alert.")]
        ),
        verify=reject_once("safety_alerts", omit_recheck=True),
        repair=replace("safety_alerts", "Corrected alert with no verification."),
    )
    # CONTRACT CHANGED, WITH EVIDENCE (2026-09-07). The property this guards is
    # that SILENCE FROM THE RECHECK IS NOT A PASS: the repaired-but-unverified
    # content must not reach the patient, and it does not — the claim is
    # withheld, the field is delivered empty, and the delivery gate refuses the
    # plan until the doctor writes it. Discarding the rest of the plan for it is
    # the separate defect measured on staging job 7b339519.
    assert "safety_alerts" in o.withheld_paths
    body = (o.artifact or {}).get("plan") or {}
    assert "Corrected alert with no verification." not in str(body.get("safety_alerts") or "")
    if o.artifact is not None:
        from app.features.plan_generation.application.candidate_delivery import may_deliver

        decision = may_deliver(o.artifact, None)
        assert not decision.permitted
        assert any("safety_alerts" in reason for reason in decision.reasons), decision.reasons


# ── 10: an authored abstention is a hold, not an actionable plan ────────────


def test_an_authored_contraindication_holds_the_run():
    def author(req, v):
        v = h.author(req, v)
        v["plan"]["verdict"] = "contraindicated"
        v["plan"]["abstention_reason"] = "Rehabilitation is contraindicated pending review."
        return v

    o, _ = run(author=author)
    assert o.disposition != "PROCEED"
    # NEVER-FAIL d11: an authored abstention is a HOLD the doctor answers on a
    # delivered draft; nothing actionable leaves.
    from app.features.plan_generation.application import doctor_draft
    from tests.never_fail_support import assert_delivered_as_draft

    generated = assert_delivered_as_draft(o, cause=doctor_draft.CLINICAL_QUESTION)
    assert generated.plan.verdict.value == "contraindicated"
    assert generated.is_actionable is False
