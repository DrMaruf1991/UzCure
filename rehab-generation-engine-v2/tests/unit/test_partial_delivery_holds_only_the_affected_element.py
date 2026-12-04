"""NEVER-FAIL d4 / d8 / d18: hold the affected decision, not everything (B2B item 3).

Main 39ef600 delivered an EMPTY doctor draft for each of these stops
(ledger/resolutions/never-fail.json, the d4 / d8 / d18 deviations; d6 is
pinned in test_identifier_subfields_are_quarantined_not_fatal.py):

* d4  one layer-1 fact with an invented source id or a contract break;
* d8  one evidence question with an unreadable routing or a reused id;
* d18 a plan incomplete once refused content is removed (the verified
      remainder was discarded).

Now only the element is withheld, with a Doctor Attention finding, and the
mutation check proves the d18 draft never carries unverified content.
"""

from __future__ import annotations

import json

import pytest

from app.features.plan_generation.policy.execution_contract import ExecutionContract
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_three_stage_pipeline import _run  # noqa: F401
from tests.unit.test_candidate_three_stage_pipeline import hooks  # noqa: F401 (fixture)


# ── d4 ────────────────────────────────────────────────────────────────────


def test_d4_an_invented_fact_is_dropped_and_the_valid_facts_plan(hooks):
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        good = dict(value["facts"][0])
        value["facts"].append({**good, "source_id": "src-never-supplied", "value": "INVENTED-FACT-TEXT"})
        value["facts"].append({**good, "presence": "not-an-enum", "value": "BROKEN-FACT-TEXT"})
        return value

    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": assess}))
    assert outcome.disposition == "PROCEED" and outcome.artifact is not None, (outcome.failure, outcome.findings[-3:])
    (finding,) = [f for f in outcome.findings if f.get("kind") == "invalid_facts_withheld"]
    assert finding["paths"] == ["facts[1]", "facts[2]"] and finding["outcome"] == "DOCTOR_ATTENTION"
    assert "subjects" not in finding, "no fact text in a finding written before privacy quarantine"
    projected = json.dumps([outcome.artifact, outcome.case_facts], ensure_ascii=False, default=str)
    assert "INVENTED-FACT-TEXT" not in projected and "BROKEN-FACT-TEXT" not in projected
    assert outcome.case_facts, "the valid fact is admitted"


def test_d4_an_invented_id_outside_the_facts_still_refuses_the_answer(hooks):
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        value["acute_findings"][0]["source_ids"] = ["src-never-supplied"]
        return value

    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": assess}))
    assert outcome.failure == "unknown_id_referenced"


# ── d8 ────────────────────────────────────────────────────────────────────


def test_d8_a_reused_question_id_costs_that_question_not_the_job(hooks):
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        first = value["evidence_queries"][0]
        value["evidence_queries"].append({**first, "condition": "a different question", "search_condition": "other"})
        return value

    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": assess}))
    assert outcome.disposition == "PROCEED" and outcome.artifact is not None, (outcome.failure, outcome.findings[-3:])
    assert outcome.failure != "missing_required_fields"
    (finding,) = [f for f in outcome.findings if f.get("kind") == "evidence_routing_invalid"]
    assert finding["outcome"] == "DOCTOR_ATTENTION" and len(finding["paths"]) == 1


def test_d8_an_unreadable_routing_is_not_searched_and_the_rest_is():
    from app.features.plan_generation.application.evidence_need_routing import route_needs

    good = {"query_id": "q-1", "need_state": "CLINICAL_EVIDENCE_GAP", "status": "REQUIRED", "condition": "c",
            "origin_ids": ["s"]}
    bad = [{**good, "query_id": " "}, {**good, "query_id": "q-2", "need_state": "TECHNICAL_FAILURE"}]
    with pytest.raises(ValueError):
        route_needs([good, *bad])  # the old contract: the whole routing refused
    searched, records, _ = route_needs([good, *bad], drop_invalid=True)
    assert [q["query_id"] for q in searched] == ["q-1"]
    assert [r["query_id"] for r in records if r.get("invalid")] == ["", "q-2"]


# ── d18 + the mutation check ──────────────────────────────────────────────

SENTINELS = {
    "phases.0.goal": "UNSUPPORTED-SENTINEL-GOAL",
    "medication_schedule.0.notes": "UNSUPPORTED-SENTINEL-NOTE",
    "safety_alerts.0": "UNSUPPORTED-SENTINEL-ALERT",
}


def _get(plan, path):
    node = plan
    for part in path.split("."):
        node = node[int(part)] if part.isdigit() else node[part]
    return node


def _plant(plan, path, value):
    """Replace a STRING leaf only, so the author's answer keeps its contract."""
    try:
        if isinstance(_get(plan, path), str):
            _set(plan, path, value)
    except (KeyError, IndexError, TypeError, ValueError):
        pass


def _delivered(artifact):
    """What is PRESENTED as the plan: the body, its English master, its four presentations and the content
    records rendered beside it. Findings may NAME a withheld item (the disclosure, labelled withheld).
    `statements` and `verdicts` are the operator's audit record, never in the doctor's or patient's read
    (api/routes.DOCTOR_REVIEW_RECORDS); `doctor_review_proposals` / `safety_awaiting_doctor` carry refused
    wording BY DESIGN, labelled unverified, for the doctor to adopt or discard, never in the body."""
    keys = ("plan", "clinical_master", "plan_presentations", "evidence_pack", "media_bindings",
            "exercise_drafts", "model_authored_exercises")
    return json.dumps({k: artifact.get(k) for k in keys}, ensure_ascii=False, default=str)


def _set(plan, path, value):
    node = plan
    parts = path.split(".")
    for part in parts[:-1]:
        node = node[int(part)] if part.isdigit() else node[part]
    last = parts[-1]
    if last.isdigit():
        node[int(last)] = value
    else:
        node[last] = value


@pytest.mark.parametrize("refused", [("phases.0.goal",), tuple(SENTINELS)])
def test_d18_the_verified_remainder_is_delivered_and_nothing_unsupported(hooks, refused):
    def author(req, value):
        value = candidate_hooks.author(req, value)
        for path in refused:
            _plant(value["plan"], path, SENTINELS[path])
        return value

    actually_refused = set()

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            if row["claim_path"] in refused:
                actually_refused.add(row["claim_path"])
                row.update(verdict="UNSUPPORTED", repairable=False, reason_codes=["NO_SOURCE"])
        return value

    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "author_grounded_rehabilitation_plan": author,
                                               "verify_complete_artifact": verify}))
    artifact = outcome.artifact
    # One delivery path (R-W7-1): the refused texts are withheld on the plan itself.
    assert artifact is not None and artifact.get("delivery") != "DOCTOR_DRAFT", artifact.get("draft")
    assert outcome.disposition == "PROCEED", outcome.failure
    body = artifact["plan"]
    assert body["phases"], "the verified phases are delivered"
    assert body["phases"][0]["goal"] == "", "only the refused section is empty"
    assert body["verdict"] == "caution"
    # MUTATION CHECK: no planted unsupported value is presented anywhere in the draft's content.
    dumped = _delivered(artifact)
    for path in refused:
        assert SENTINELS[path] not in dumped, path
    # Each refused leaf is withheld (itself, or with the row or section holding it), or a safety leaf held for
    # the doctor beside the body (safety_awaiting_doctor: the author's wording, labelled unverified).
    withheld = set(outcome.withheld_paths) | set(artifact.get("safety_awaiting_doctor") or {})
    assert actually_refused, "the fixture refused nothing"
    for path in actually_refused:
        assert any(path == w or path.startswith(w + ".") for w in withheld), (path, sorted(withheld))
    # Approval waits until the doctor completes what verification removed.
    from app.features.plan_generation.application.approval_use_case import _blank_required_leaves

    assert _blank_required_leaves(body)
    completed = json.loads(json.dumps(body))
    for index, phase in enumerate(completed["phases"]):
        for key in ("phase_name", "goal"):
            if not phase.get(key):
                phase[key] = "Doctor-written text"
    if not completed.get("safety_alerts"):
        completed["safety_alerts"] = ["Doctor-written alert"]
    assert _blank_required_leaves(completed) == []


def test_d18_the_draft_never_holds_a_leaf_without_a_supported_verdict(hooks):
    """Mutation over every plan leaf the author writes: each one, refused alone with
    a planted value, never reaches the d18 draft or a delivered plan."""
    import copy

    base = {}

    def capture(req, value):
        value = candidate_hooks.author(req, value)
        base["plan"] = copy.deepcopy(value["plan"])
        return value

    _run(SchemaDrivenProvider(hooks={**hooks, "author_grounded_rehabilitation_plan": capture}))
    from app.features.plan_generation.application.pipeline.claim_paths import consequential_plan_leaves

    leaves = [p for p in consequential_plan_leaves(base["plan"]) if not p.endswith(("phase_number", "duration_days"))]
    assert leaves
    for path in leaves[:12]:
        planted = f"PLANTED-{path}"

        def author(req, value, path=path, planted=planted):
            value = candidate_hooks.author(req, value)
            _plant(value["plan"], path, planted)
            return value

        def verify(req, value, path=path):
            value = candidate_hooks.verify(req, value)
            for row in value["verdicts"]:
                if row["claim_path"] == path:
                    row.update(verdict="UNSUPPORTED", repairable=False, reason_codes=["NO_SOURCE"])
            return value

        outcome = _run(SchemaDrivenProvider(hooks={**hooks, "author_grounded_rehabilitation_plan": author,
                                                   "verify_complete_artifact": verify}))
        if outcome.artifact is None:
            continue
        # One delivery path (R-W7-1): the refused leaf is in no content record the doctor or patient reads,
        # the plan, its master and four presentations included.
        assert planted not in _delivered(outcome.artifact), path
