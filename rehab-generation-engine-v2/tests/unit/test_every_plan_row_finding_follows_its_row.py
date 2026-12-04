"""Every finding about a plan ROW names that row wherever it is now (root 4.1).

V5 (9ff8298) gave exercises a server-stamped `occurrence_id`. Every other plan
list kept identity by array position: `prune_plan` (pipeline/plan_body.py)
compacts every list, `c4_findings` keeps the AUTHORED path, and
`review_queue._target` resolved only exercises. Advisor probe on f95ee6f:
medication_schedule [Invented-A, Metformin, Warfarin] with row 0 withheld; a
finding about Warfarin kept `medication_schedule.2`, which the delivered plan
does not have. Live staging tka 8b29f360: the withheld-claims finding about
"Tapentadol" (authored medication_schedule.7) is targeted at
medication_schedule.7, which the delivered plan shows as "Cholecalciferol"
(audit-2026-10-11/evidence/staging-probes/ROW-IDENTITY/before.txt). The web
compensated by shifting paths client-side (plan-finding-target.ts:19-31).

ONE mechanism for every list (domain/plan_rows): every row has an occurrence
id (an object row carries it, stamped by the server when the authored plan
exists; a scalar row's id is derived from its whole value); a finding records
the occurrence it is about when raised; every reader resolves it against the
plan it reads (delivered, or the doctor's edit) to the row's current path, or
to "not delivered".
"""

from __future__ import annotations

import copy
import json

import pytest

from app.features.plan_generation.application.candidate_runner import c4_findings
from app.features.plan_generation.application.pipeline.plan_body import prune_plan
from app.features.plan_generation.domain.finding_subjects import subjects_for
from app.features.plan_generation.domain.findings import annotate_findings


def _stamp(plan: dict) -> dict:
    from app.features.plan_generation.domain.plan_rows import stamp_rows

    stamp_rows(plan)
    return plan


# (list path, row factory, a field of an object row or None for a scalar row)
LISTS = [
    ("medication_schedule", lambda i: {"medication": f"Med-{i}", "dose": f"{i + 1} mg", "frequency": "daily",
                                       "time": "morning", "instructions": "with food", "duration": "ongoing",
                                       "dose_times": ["08:00"], "notes": ""}, "dose"),
    ("safety_alerts", lambda i: {"alert": f"Alert-{i}", "detail": f"Detail-{i}"}, "detail"),
    ("drug_interactions", lambda i: {"title": f"Pair-{i}", "description": f"Desc-{i}", "severity": "Caution"},
     "description"),
    ("diet_plan.recommended_foods", lambda i: {"category": f"Food-{i}", "examples": f"Ex-{i}", "purpose": "p"},
     "examples"),
    ("diet_plan.foods_to_avoid", lambda i: {"category": f"Avoid-{i}", "reason": f"Reason-{i}"}, "reason"),
    ("diet_plan.supplements", lambda i: {"name": f"Supp-{i}", "reason": f"Why-{i}", "frequency": "daily",
                                         "duration": "4 weeks"}, "reason"),
    ("diet_plan.tailored_for", lambda i: f"Tailored-{i}", None),
    ("diet_plan.additional_recommendations", lambda i: f"Recommendation-{i}", None),
    ("reassessment", lambda i: f"Reassess-{i}", None),
    ("uncertainty", lambda i: f"Uncertain-{i}", None),
    ("omitted_sections", lambda i: {"section": f"Section-{i}", "reason": f"Omitted-{i}"}, "reason"),
    ("goals", lambda i: {"text": f"Goal-{i}", "kind": "primary"}, "text"),
]


def _plan_with(list_path: str, make) -> dict:
    plan = {
        "plan_metadata": {"diagnosis_short": "Synthetic"},
        "phases": [{"phase_number": 1, "phase_name": "P1", "goal": "Goal", "duration": "Weeks 1-2",
                    "exercises": [{"name": "Walk", "exercise_id": "REG_0", "sets": 2, "reps": 8,
                                   "days_per_week": 3}]}],
        "diet_plan": {"tailored_for": [], "recommended_foods": [], "foods_to_avoid": [], "supplements": [],
                      "additional_recommendations": []},
    }
    rows = [make(i) for i in range(3)]
    head, _, tail = list_path.partition(".")
    if tail:
        plan[head][tail] = rows
    else:
        plan[head] = rows
    return plan


def _at(plan: dict, path: str | None):
    if path is None:
        return None
    value = plan
    for part in path.split("."):
        try:
            value = value[int(part)] if isinstance(value, list) else value[part]
        except (KeyError, IndexError, ValueError, TypeError):
            return None
    return value


def _raise(code: str, paths: list[str], authored: dict) -> dict:
    return {"kind": code, "outcome": "DOCTOR_ATTENTION", "detail": "x", "paths": paths,
            "subjects": subjects_for(paths, plan=authored)}


def _run(list_path: str, make, field: str | None):
    authored = _stamp(_plan_with(list_path, make))
    about_kept = [f"{list_path}.2"] + ([f"{list_path}.2.{field}"] if field else [])
    raised = [_raise("ROW_ATTENTION", about_kept, authored),
              _raise("UNVERIFIED_CLAIMS_WITHHELD", [f"{list_path}.0"], authored)]
    delivered = prune_plan(authored, [f"{list_path}.0"])
    rows = [row.model_dump() for row in c4_findings(raised, "en", delivered)]
    return authored, delivered, rows


@pytest.mark.parametrize("list_path,make,field", LISTS, ids=[row[0] for row in LISTS])
def test_a_finding_about_a_shifted_row_names_the_row_where_it_is_delivered(list_path, make, field):
    authored, delivered, rows = _run(list_path, make, field)
    view = annotate_findings({**delivered, "findings": rows})
    kept = [r for r in view["findings"] if r["code"] == "ROW_ATTENTION"]
    assert kept, "the finding about the kept row was emitted"
    for row in kept:
        assert row["row"]["delivered"] is True, row
        # The delivered row at the server's address is the authored row 2, not row 1 or nothing.
        assert _at(delivered, row["row"]["path"]) == _at(authored, f"{list_path}.2")
        assert row["row"]["path"] == f"{list_path}.1"


@pytest.mark.parametrize("list_path,make,field", LISTS, ids=[row[0] for row in LISTS])
def test_a_finding_about_a_withheld_row_says_it_is_not_delivered_and_is_a_record(list_path, make, field):
    _, delivered, rows = _run(list_path, make, field)
    view = annotate_findings({**delivered, "findings": rows})
    [removed] = [r for r in view["findings"] if r["code"] == "UNVERIFIED_CLAIMS_WITHHELD"]
    assert removed["row"]["delivered"] is False and removed["row"]["path"] is None
    assert removed["gate"] == "record"  # nothing on the screen to edit


@pytest.mark.parametrize("list_path,make,field", LISTS, ids=[row[0] for row in LISTS])
def test_the_queue_sends_the_doctor_to_the_current_row_and_never_to_a_removed_one(list_path, make, field):
    from app.features.plan_generation.application.review_contract import build_review

    authored, delivered, rows = _run(list_path, make, field)
    result = {**delivered, "findings": rows, "safety_alerts": delivered.get("safety_alerts") or []}
    from app.features.plan_generation.application.review_queue import is_decision

    review = build_review(status="succeeded", episode_status="open", edit_count=0, result=result, view=result)
    # plan-review/1.2.0 (UI-R9): a finding group is a decision or a read-only note; the
    # current-row invariant holds over both lists, and each item is in the list its gate says.
    groups = [(item, listed) for listed in ("decision_queue", "notes") for item in review[listed]
              if item["kind"] == "finding_group"]
    assert all((listed == "decision_queue") == is_decision(item) for item, listed in groups), groups
    targets = [t for item, _ in groups for t in item["targets"] if t.startswith(list_path + ".")]
    assert targets, (review["decision_queue"], review["notes"])
    row_paths = {".".join(t.split(".")[: len(list_path.split(".")) + 1]) for t in targets}
    assert row_paths == {f"{list_path}.1"}
    assert all(_at(result, p) == _at(authored, f"{list_path}.2") for p in row_paths)


def test_the_advisor_probe_medicine_and_alert_after_a_withheld_earlier_row():
    """The executed advisor probe (ROOT-OF-ROOTS 4.1), with the release's own functions."""
    authored = _stamp({"plan_metadata": {}, "phases": [], "medication_schedule": [
        {"medication": "Invented-A", "dose": "1", "frequency": "daily", "notes": ""},
        {"medication": "Metformin", "dose": "1000 mg", "frequency": "twice daily", "notes": ""},
        {"medication": "Warfarin", "dose": "3 mg", "frequency": "daily", "notes": ""},
    ], "safety_alerts": [{"alert": "A0", "detail": ""}, {"alert": "A1", "detail": ""},
                         {"alert": "A2", "detail": ""}]})
    raised = [_raise("DRUG_LABEL_NOT_READ", ["medication_schedule.2"], authored),
              _raise("SAFETY_ALERT_UNVERIFIED", ["safety_alerts.2"], authored)]
    delivered = prune_plan(authored, ["medication_schedule.0.medication", "safety_alerts.0"])
    view = annotate_findings({**delivered, "findings": [r.model_dump() for r in c4_findings(raised, "en", delivered)]})
    where = {r["code"]: r["row"] for r in view["findings"]}
    assert _at(delivered, where["DRUG_LABEL_NOT_READ"]["path"])["medication"] == "Warfarin"
    assert _at(delivered, where["SAFETY_ALERT_UNVERIFIED"]["path"])["alert"] == "A2"


def test_a_doctor_edit_moves_the_target_with_the_row():
    """Reordering, deleting an earlier row and removing a phase: the finding follows its row."""
    authored, delivered, rows = _run("medication_schedule", LISTS[0][1], "dose")
    edited = copy.deepcopy(delivered)
    edited["medication_schedule"].reverse()
    view = annotate_findings({**edited, "findings": rows})
    moved = [r for r in view["findings"] if r["code"] == "ROW_ATTENTION"]
    assert len(moved) == 2  # the row, and its dose
    assert all(_at(edited, row["row"]["path"])["medication"] == "Med-2" for row in moved)
    assert {row["row"]["path"] for row in moved} == {"medication_schedule.0"}

    scalar_authored, scalar_delivered, scalar_rows = _run("reassessment", LISTS[8][1], None)
    scalar_edited = copy.deepcopy(scalar_delivered)
    del scalar_edited["reassessment"][0]
    view = annotate_findings({**scalar_edited, "findings": scalar_rows})
    [row] = [r for r in view["findings"] if r["code"] == "ROW_ATTENTION"]
    assert row["row"]["path"] == "reassessment.0" and _at(scalar_edited, row["row"]["path"]) == "Reassess-2"

    plan = _stamp({"plan_metadata": {}, "phases": [
        {"phase_number": n, "phase_name": f"P{n}", "goal": f"Goal-{n}", "progression_criteria": f"Advance-{n}",
         "exercises": [{"name": f"Ex-{n}", "exercise_id": f"R{n}", "sets": 1, "reps": 1, "days_per_week": 1}]}
        for n in (1, 2, 3)]})
    raised = [_raise("PROGRESSION_CRITERIA_UNSOURCED", ["phases.2.progression_criteria"], plan)]
    stored = [r.model_dump() for r in c4_findings(raised, "en", plan)]
    without_first_phase = copy.deepcopy(plan)
    del without_first_phase["phases"][0]
    view = annotate_findings({**without_first_phase, "findings": stored})
    assert view["findings"][0]["row"] == {"occurrence_id": plan["phases"][2]["occurrence_id"],
                                          "path": "phases.1", "delivered": True}


def test_every_object_row_is_stamped_once_stably_and_scalar_rows_need_no_field():
    from app.features.plan_generation.domain.plan_rows import FIELD, occurrence_paths, stamp_rows

    def build():
        plan = _plan_with("medication_schedule", LISTS[0][1])
        for list_path, make, _ in LISTS[1:]:
            head, _, tail = list_path.partition(".")
            if tail:
                plan[head][tail] = [make(i) for i in range(3)]
            else:
                plan[head] = [make(i) for i in range(3)]
        return plan

    one, two = _stamp(build()), _stamp(build())
    assert one == two  # a replay of the same authored plan stamps the same ids
    paths = occurrence_paths(one)
    expected = 3 * len(LISTS) + 2  # every row of every list, the phase and its exercise
    assert len(paths) == expected and len(set(paths.values())) == expected
    before = json.dumps(one, sort_keys=True)
    stamp_rows(one)
    assert json.dumps(one, sort_keys=True) == before  # never overwritten
    assert all(isinstance(value, str) for value in one["reassessment"])  # a scalar row stays a scalar
    assert FIELD in one["phases"][0] and FIELD in one["phases"][0]["exercises"][0]


def test_the_row_identity_is_never_a_verified_leaf_never_content_and_never_authored():
    from app.features.plan_generation.application.llm_functions import (
        DELIVERED_PLAN_SCHEMA,
        _SERVER_OWNED_PLAN_FIELDS,
    )
    from app.features.plan_generation.application.pipeline.claim_paths import consequential_plan_leaves
    from app.features.plan_generation.domain.plan_rows import FIELD

    plan = _stamp(_plan_with("medication_schedule", LISTS[0][1]))
    plan["safety_alerts"] = [{"alert": "", "detail": "", FIELD: "row-0"}]
    leaves = consequential_plan_leaves(plan)
    assert not [leaf for leaf in leaves if leaf.endswith("." + FIELD)]
    assert "safety_alerts" not in leaves  # an emptied row is not content because it has an id
    assert FIELD in _SERVER_OWNED_PLAN_FIELDS
    assert FIELD not in json.dumps(DELIVERED_PLAN_SCHEMA)


def test_every_row_model_keeps_the_identity_through_the_plan_entity():
    from app.features.plan_generation.domain.entities import GeneratedPlan
    from app.features.plan_generation.domain.plan_rows import FIELD, occurrence_paths

    from tests.bench.candidate_hooks import delivered_plan

    plan = delivered_plan(["REG_A", "REG_B"])
    for list_path, make, _ in LISTS:
        head, _, tail = list_path.partition(".")
        if tail:
            plan[head][tail] = [make(i) for i in range(3)]
        else:
            plan[head] = [make(i) for i in range(3)]
    _stamp(plan)
    dumped = GeneratedPlan.model_validate(plan).model_dump(mode="json")
    assert occurrence_paths(dumped) == occurrence_paths(plan)
    assert FIELD in dumped["medication_schedule"][0]


def test_the_row_sections_cover_every_list_of_plan_content():
    """A new list section of the plan cannot silently fall back to positional identity."""
    import typing

    from app.features.plan_generation.domain.entities import DietPlan, GeneratedPlan
    from app.features.plan_generation.domain.plan_rows import ROW_SECTIONS

    server_records = {"claim_provenance", "findings", "evidence_gaps", "case_facts", "untranslated_terms"}
    content_lists = {
        name for name, field in GeneratedPlan.model_fields.items()
        if (typing.get_origin(field.annotation) is list or field.annotation is DietPlan)
        and name not in server_records
    }
    assert content_lists <= ROW_SECTIONS, content_lists - ROW_SECTIONS


def test_a_repair_of_a_stamped_plan_is_judged_on_its_authored_content_and_keeps_the_row():
    """V5's stamp put a server key the delivered schema closes out (additionalProperties
    false) into the authored plan, so the whole-plan schema check of EVERY bounded repair
    failed and the repair was dropped (measured on d0ab73e with a stored staging plan: a
    valid reworded alert is accepted before stamping, refused after). A repaired row is
    the same occurrence: it keeps its identity."""
    from app.features.plan_generation.application.llm_functions import DELIVERED_PLAN_SCHEMA
    from app.features.plan_generation.application.plan_value_contract import replacement_plan
    from app.features.plan_generation.policy.failure_policy import schema_violations
    from tests.bench.candidate_hooks import delivered_plan

    plan = delivered_plan(["REG_A", "REG_B"])
    plan["safety_alerts"] = [{"alert": f"Alert-{i}", "detail": f"Detail-{i}"} for i in range(3)]
    assert schema_violations(plan, DELIVERED_PLAN_SCHEMA) == []
    _stamp(plan)
    before = plan["safety_alerts"][1]["occurrence_id"]
    value = json.dumps({"alert": "Alert-1", "detail": "Detail-1, reworded"})
    updated = replacement_plan(plan, "safety_alerts.1", value, allowed_paths={"safety_alerts.1"},
                               schema=DELIVERED_PLAN_SCHEMA)
    assert updated is not None, "a schema-valid repair of a stamped plan is accepted"
    assert updated["safety_alerts"][1]["detail"] == "Detail-1, reworded"
    assert updated["safety_alerts"][1]["occurrence_id"] == before
    exercise = {k: v for k, v in plan["phases"][0]["exercises"][0].items() if k != "occurrence_id"}
    updated = replacement_plan(plan, "phases.0.exercises.0", json.dumps({**exercise, "reps": 12}),
                               allowed_paths={"phases.0.exercises.0"}, schema=DELIVERED_PLAN_SCHEMA)
    assert updated is not None
    assert updated["phases"][0]["exercises"][0]["occurrence_id"] == plan["phases"][0]["exercises"][0]["occurrence_id"]


def test_the_pipeline_stamps_every_row_and_every_row_finding_carries_its_occurrence(monkeypatch):
    """End to end through the real candidate pipeline (bench provider, no network)."""
    from app.features.plan_generation.application.candidate_runner import presented_plan_body
    from tests.bench import candidate_hooks
    from tests.unit.test_october_policy_execution import run

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    outcome, _, _ = run()
    plan = outcome.artifact["plan"]
    objects = [row for section in ("phases", "medication_schedule", "drug_interactions", "safety_alerts")
               for row in plan.get(section) or [] if isinstance(row, dict)]
    objects += [row for key in ("recommended_foods", "foods_to_avoid", "supplements")
                for row in (plan.get("diet_plan") or {}).get(key) or []]
    assert objects and all(str(row.get("occurrence_id") or "") for row in objects)
    presented, language = presented_plan_body(outcome.artifact, "en")
    from app.features.plan_generation.domain.plan_rows import occurrence_paths, row_path

    current = occurrence_paths(presented)
    for row in c4_findings(outcome.findings, language, presented):
        if row.claim_path and row_path(row.claim_path) and row.subject_source == "plan":
            assert row.row_occurrence, row
            assert row.row_occurrence in current or row.gate in ("record", "safety_decision"), row
