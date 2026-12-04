"""Every exercise finding names THE exercise it is about, after pruning and edits (root V5).

Staging stroke job bdd24020 (engine 61743d5): the pipeline raised the asset
finding "instructions or demonstration missing" about the authored
phases.1.exercises.0 "Practicing Transfers" and phases.1.exercises.2
"Conversation Therapy"; verification then withheld the transfers row and
`prune_plan` (pipeline/plan_body.py:232-279) compacted phase 1, so
phases.1.exercises.0 became "Assisted Walking Training" and
phases.1.exercises.2 no longer existed. The finding kept the authored position
(candidate_pipeline.py:2489-2494), the queue targeted it, and the doctor was
sent to the wrong card (staging-probes/V5/probe.js, before.txt). Findings
raised after the prune used delivered positions, so one plan mixed two
coordinate systems.

The fix: the server stamps each exercise occurrence with an id the moment the
authored plan exists; a finding records the occurrence it is about when it is
raised; every reader resolves it to the exercise's current path.
"""

from __future__ import annotations

import copy

from app.features.plan_generation.application.candidate_runner import c4_findings
from app.features.plan_generation.application.pipeline.plan_body import prune_plan
from app.features.plan_generation.domain.finding_subjects import subjects_for
from app.features.plan_generation.domain.findings import annotate_findings


def _authored() -> dict:
    """The stroke plan as authored: phase 1 holds transfers, walking, conversation."""
    names = [["Static sitting balance", "Static standing balance"],
             ["Practicing Transfers", "Assisted Walking Training", "Conversation Therapy"],
             ["Toileting Training", "Stair Negotiation"]]
    return {
        "plan_metadata": {"diagnosis_short": "Synthetic"},
        "phases": [{"phase_number": i + 1, "phase_name": f"P{i + 1}", "goal": "Goal",
                    "exercises": [{"name": n, "exercise_id": f"REG_{i}{k}", "sets": 2, "reps": 8,
                                   "days_per_week": 3} for k, n in enumerate(row)]}
                   for i, row in enumerate(names)],
    }


def _stamp(plan: dict) -> dict:
    from app.features.plan_generation.domain.plan_rows import stamp_rows as stamp_occurrences

    stamp_occurrences(plan)
    return plan


def _raise_and_prune():
    authored = _stamp(_authored())
    asset_paths = ["phases.1.exercises.0", "phases.1.exercises.2"]
    raised = [{"kind": "registry_asset_review_required", "outcome": "DOCTOR_ATTENTION", "detail": "asset",
               "paths": asset_paths, "subjects": subjects_for(asset_paths, plan=authored)}]
    delivered = prune_plan(authored, ["phases.1.exercises.0", "phases.0.exercises.0"])
    rows = [row.model_dump() for row in c4_findings(raised, "en", delivered)]
    return authored, delivered, rows


def _name_at(plan: dict, path: str | None):
    if not path:
        return None
    _, p, _, e = path.split(".")
    return plan["phases"][int(p)]["exercises"][int(e)]["name"]


def test_a_finding_about_a_shifted_exercise_names_its_delivered_card():
    _, delivered, rows = _raise_and_prune()
    view = annotate_findings({**delivered, "findings": rows})
    by_subject = {row["subject"]: row for row in view["findings"]}
    conversation = by_subject["Conversation Therapy"]["exercise"]
    assert conversation["delivered"] is True
    assert _name_at(delivered, conversation["path"]) == "Conversation Therapy"


def test_a_finding_about_a_withheld_exercise_targets_no_card_and_is_a_record():
    _, delivered, rows = _raise_and_prune()
    view = annotate_findings({**delivered, "findings": rows})
    transfers = next(row for row in view["findings"] if row["subject"] == "Practicing Transfers")
    assert transfers["exercise"] == {"occurrence_id": transfers["exercise_occurrence"], "path": None,
                                     "delivered": False}
    assert transfers["gate"] == "record"  # nothing on the screen to edit


def test_the_queue_targets_the_delivered_exercise_never_a_shifted_position():
    from app.features.plan_generation.application.review_contract import build_review

    _, delivered, rows = _raise_and_prune()
    result = {**delivered, "findings": rows, "safety_alerts": []}
    review = build_review(status="succeeded", episode_status="open", edit_count=0, result=result, view=result)
    # Every review record (decisions and notes, plan-review/1.2.0) targets the delivered card.
    targets = [t for item in review["decision_queue"] + review["notes"] if item["kind"] == "finding_group"
               for t in item["targets"]]
    assert [_name_at(delivered, t) for t in targets] == ["Conversation Therapy"]


def test_a_doctor_reorder_moves_the_target_with_the_exercise():
    _, delivered, rows = _raise_and_prune()
    edited = copy.deepcopy(delivered)
    edited["phases"][1]["exercises"].reverse()  # the doctor reorders phase 2
    view = annotate_findings({**edited, "findings": rows})
    conversation = next(r for r in view["findings"] if r["subject"] == "Conversation Therapy")["exercise"]
    assert _name_at(edited, conversation["path"]) == "Conversation Therapy"


def test_stamping_is_stable_unique_and_never_overwrites():
    from app.features.plan_generation.domain.plan_rows import FIELD, stamp_rows as stamp_occurrences

    one, two = _stamp(_authored()), _stamp(_authored())
    ids = [ex[FIELD] for ph in one["phases"] for ex in ph["exercises"]]
    assert ids == [ex[FIELD] for ph in two["phases"] for ex in ph["exercises"]]  # a replay stamps the same ids
    assert len(set(ids)) == len(ids)
    stamp_occurrences(one)
    assert ids == [ex[FIELD] for ph in one["phases"] for ex in ph["exercises"]]


def test_the_occurrence_id_survives_the_plan_entity_and_is_never_authored():
    from app.features.plan_generation.application.llm_functions import _SERVER_OWNED_PLAN_FIELDS
    from app.features.plan_generation.domain.entities import Exercise

    assert Exercise.model_validate({"name": "x", "occurrence_id": "ex-1"}).occurrence_id == "ex-1"
    assert "occurrence_id" in _SERVER_OWNED_PLAN_FIELDS


def test_the_pipeline_stamps_every_delivered_exercise_and_its_findings_carry_it(monkeypatch):
    """End to end through the real candidate pipeline (bench provider, no network)."""
    from app.features.plan_generation.application.candidate_runner import presented_plan_body
    from tests.bench import candidate_hooks
    from tests.unit.test_october_policy_execution import run

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    outcome, _, _ = run()
    plan = outcome.artifact["plan"]
    exercises = [ex for ph in plan["phases"] for ex in ph["exercises"]]
    assert exercises and all(str(ex.get("occurrence_id") or "").startswith("ex-") for ex in exercises)
    presented, language = presented_plan_body(outcome.artifact, "en")
    rows = c4_findings(outcome.findings, language, presented)
    for row in rows:
        if row.exercise_occurrence:
            assert row.exercise_occurrence in {ex["occurrence_id"] for ph in presented["phases"]
                                               for ex in ph["exercises"]} or row.gate in ("record", "safety_decision")


def test_a_job_stored_before_occurrence_ids_reprojects_to_the_right_cards():
    """The stored staging stroke job (bdd24020) has no occurrence ids: its rows carry
    the authored position (asset findings) or the delivered one (registry-metadata
    findings). Resolved on read through the signed artifact's record of what the
    prune removed, every row names its own exercise or none (old jobs keep loading)."""
    from app.features.plan_generation.application.review_contract import build_review

    delivered = prune_plan(_authored(), ["phases.1.exercises.0", "phases.0.exercises.0"])

    def row(fid, code, path, subject):
        return {"finding_id": fid, "code": code, "claim_path": path, "outcome": "DOCTOR_ATTENTION",
                "message_key": f"finding.{code}", "detail": "", "subject": subject, "subject_source": "plan"}

    stored = {**delivered, "safety_alerts": [], "__meta": {"artifact": {
        "withheld": ["phases.1.exercises.0", "phases.0.exercises.0"]}},
        "findings": [row("a1", "REGISTRY_ASSET_REVIEW_REQUIRED", "phases.1.exercises.0", "Practicing Transfers"),
                     row("a2", "REGISTRY_ASSET_REVIEW_REQUIRED", "phases.1.exercises.2", "Conversation Therapy"),
                     row("w1", "UNVERIFIED_CLAIMS_WITHHELD", "phases.0.exercises.0", "Static sitting balance"),
                     row("m1", "REGISTRY_CONTRAINDICATIONS_NOT_RECORDED", "phases.1.exercises.1",
                         "Conversation Therapy")]}
    view = annotate_findings(stored)
    where = {r["finding_id"]: r["exercise"] for r in view["findings"]}
    assert where["a1"] == {"occurrence_id": None, "path": None, "delivered": False}
    assert where["w1"] == {"occurrence_id": None, "path": None, "delivered": False}
    assert _name_at(delivered, where["a2"]["path"]) == "Conversation Therapy"
    assert _name_at(delivered, where["m1"]["path"]) == "Conversation Therapy"
    review = build_review(status="succeeded", episode_status="open", edit_count=0, result=stored, view=stored)
    [asset] = [i for i in review["decision_queue"] + review["notes"] if i["code"] == "REGISTRY_ASSET_REVIEW_REQUIRED"]
    assert [_name_at(delivered, t) for t in asset["targets"]] == ["Conversation Therapy"]
