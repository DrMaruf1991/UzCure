"""HX F-G14: one generation repeated deterministic work on unchanged input.

The forensic execution graph (2026-10-01, G-execution-graph F-G14) listed, per job: the signed policy
loaded three times, the snapshot sources verified four times (seven at 879cf4c), each model answer
schema-checked three times, the timeline derived twice, registry names bound two or three times and the
assignment checked twice. Each is now either done once and passed down, or shown to be an independent
check on input that changed in between:

  timeline        derived once; the second derivation read the first one's output as authored and
                  erased its record (OM-78: a single phase whose authored length disagreed with the
                  total lost PHASE_SPLIT_DOES_NOT_MATCH_TOTAL and read VERIFIED). Passed down.
  names           bound again after the repair only when the repair changed an exercise.
  answer schema   the recovery wrapper validates each answer against the exact wire schema and the
                  result travels with the answer; the pipeline's own grading schema is a loosening of
                  that wire schema (proven below), so it is not checked again. A pipeline run without
                  the wrapper (bench, replay) still checks.
  the verifier's  envelope is checked again on the MERGED verdicts of every batch, with the server's
                  contract and policy versions: a different payload, so an independent check.
  the provider's  strict decode happens at the vendor; the server's check is the one that does not
                  depend on a provider doing its job (a recorded or fallback answer), so it stays.
(The worker-side repetitions, policy and snapshot, are in
tests/features/plan_generation/jobs/test_the_worker_loads_and_verifies_once.py; the assignment
re-check in tests/features/plan_generation/infrastructure/test_the_chart_is_read_once_for_generation.py.)
"""
from __future__ import annotations

import json
from collections import Counter

import pytest
from jsonschema import Draft202012Validator

from app.features.plan_generation.application import candidate_pipeline
from app.features.plan_generation.policy import failure_policy
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_final_plan_contract import run
from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


# ── timeline: derived once, its record kept ──


def test_a_single_phase_length_that_disagrees_with_the_total_reaches_the_outcome(monkeypatch):
    derivations = []
    real = candidate_pipeline.derive_timeline

    def counted(plan):
        derivations.append(1)
        return real(plan)

    monkeypatch.setattr(candidate_pipeline, "derive_timeline", counted)

    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"]["phases"][0]["duration_days"] = 10  # 8 weeks are 56 days
        return value

    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author})
    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.timeline.get("authored") == {"phases.0.duration_days": 10}, outcome.timeline
    assert "PHASE_SPLIT_DOES_NOT_MATCH_TOTAL" in outcome.timeline["problems"]
    assert outcome.timeline["state"] == "AWAITING_DOCTOR"
    assert outcome.artifact["plan"]["phases"][0]["duration_days"] == 56
    assert len(derivations) == 1, f"the timeline was derived {len(derivations)} times"


def test_an_agreeing_length_is_verified_as_before():
    outcome, _ = run(dict(candidate_hooks.HOOKS))
    assert outcome.timeline["problems"] == []
    assert "authored" not in outcome.timeline


# ── answer schema: checked once, by the recovery wrapper ──


def _schema_checks(monkeypatch, payloads: list | None = None) -> Counter:
    seen: Counter = Counter()
    real = failure_policy.schema_violations

    def counted(payload, schema):
        if isinstance(payload, dict) and schema:
            kind = (
                "assess" if "facts" in payload
                else "author" if "statements" in payload and "plan" in payload
                else "verify" if "verdicts" in payload
                else "other"
            )
            seen[kind] += 1
            if payloads is not None:
                payloads.append((kind, json.dumps(payload, sort_keys=True, default=str)))
        return real(payload, schema)

    monkeypatch.setattr(failure_policy, "schema_violations", counted)
    return seen


def test_each_answer_is_schema_checked_once_behind_the_recovery_wrapper(monkeypatch):
    payloads: list = []
    seen = _schema_checks(monkeypatch, payloads)
    outcome, _ = run(dict(candidate_hooks.HOOKS))
    assert outcome.disposition == "PROCEED", outcome.findings
    assert seen["assess"] == 1, seen
    assert seen["author"] == 1, seen
    # The verifier's answer: the wire envelope (wrapper), then the batch as the server
    # graded it after binding each localization claim's source, then the merged envelope.
    # The first two are different payloads (changed input), not one answer checked twice.
    verify = [text for kind, text in payloads if kind == "verify"]
    assert len(verify) == 3, seen
    assert verify[0] != verify[1], "the graded batch is the wire answer unchanged"


def test_without_the_wrapper_the_pipeline_still_checks_every_answer(monkeypatch):
    import asyncio

    from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _pipeline, CASE

    seen = _schema_checks(monkeypatch)
    provider = SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS))
    asyncio.run(_pipeline(provider).run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"]))
    assert seen["assess"] >= 1 and seen["author"] >= 1, seen


# ── the wire schema narrows the grading schema, so one check answers both ──

_RANGE_FLOORS = ("minItems", "minLength", "minimum", "minProperties")
_RANGE_CEILINGS = ("maxItems", "maxLength", "maximum", "maxProperties")
_ANNOTATIONS = {"description", "title", "examples", "default", "$comment"}


def narrows(bound, unbound) -> bool:
    """Every instance `bound` accepts, `unbound` accepts (sound for the keywords these schemas use)."""
    if bound == unbound:
        return True
    if not isinstance(bound, dict) or not isinstance(unbound, dict):
        return False
    if "enum" in bound:
        validator = Draft202012Validator(unbound)
        return all(validator.is_valid(value) for value in bound["enum"])
    if "anyOf" in bound and "anyOf" not in unbound:
        rest = {k: v for k, v in bound.items() if k != "anyOf"}
        return all(narrows({**rest, **alt}, unbound) for alt in bound["anyOf"])
    for key, value in unbound.items():
        if key in _ANNOTATIONS:
            continue
        if key not in bound:
            return False
        mine = bound[key]
        if key == "type":
            ours = set(mine if isinstance(mine, list) else [mine])
            theirs = set(value if isinstance(value, list) else [value])
            if not ours <= theirs:
                return False
        elif key == "required":
            if not set(value) <= set(mine):
                return False
        elif key == "properties":
            if set(mine) - set(value) and unbound.get("additionalProperties") is False:
                return False
            if not all(name in mine and narrows(mine[name], value[name]) for name in value):
                return False
        elif key in ("items", "additionalProperties"):
            if value is False and mine is not False:
                return False
            if isinstance(value, dict) and not narrows(mine, value):
                return False
        elif key == "anyOf":
            if not all(any(narrows(alt, theirs) for theirs in value) for alt in mine):
                return False
        elif key in _RANGE_FLOORS:
            if mine < value:
                return False
        elif key in _RANGE_CEILINGS:
            if mine > value:
                return False
        elif mine != value:
            return False
    return True


@pytest.mark.parametrize("minimum_evidence", [False, True])
@pytest.mark.parametrize("explicit_need_states", [False, True])
def test_the_assessment_wire_schema_narrows_the_graded_one(minimum_evidence, explicit_need_states):
    from app.features.plan_generation.application.assessment_source_contract import assessment_schema

    flags = dict(allow_no_external_queries=minimum_evidence, explicit_need_states=explicit_need_states)
    graded = assessment_schema((), **flags)
    for ids in (["case_history"], ["case_history", "submitted_fields", "patient360:profile"]):
        assert narrows(assessment_schema(ids, **flags), graded)


def test_the_author_wire_schema_narrows_the_graded_one():
    from app.features.plan_generation.application.llm_functions import GROUNDED_REHAB_PLAN_SCHEMA
    from app.features.plan_generation.application.pipeline.registry_orchestration import (
        author_schema_for_needs,
    )

    by_need = [
        {"need_id": "N1", "query": "balance", "candidates": [{"exercise_id": "EX-1"}, {"exercise_id": "EX-2"}]},
        {"need_id": "N2", "query": "gait", "candidates": []},
    ]
    bound = author_schema_for_needs(GROUNDED_REHAB_PLAN_SCHEMA, by_need)
    graded = author_schema_for_needs(GROUNDED_REHAB_PLAN_SCHEMA, by_need, bound=False)
    assert narrows(bound, graded)
    assert narrows(GROUNDED_REHAB_PLAN_SCHEMA, GROUNDED_REHAB_PLAN_SCHEMA)


def test_the_narrowing_check_refuses_a_loosening():
    from app.features.plan_generation.application.assessment_source_contract import assessment_schema

    graded = assessment_schema(())
    loosened = json.loads(json.dumps(graded))
    loosened["required"] = loosened["required"][1:]
    assert not narrows(loosened, graded)
    assert not narrows(graded, assessment_schema(["case_history"]))


# ── names: bound once, because nothing changes the plan after VERIFY ──
#
# Under the three-call contract (owner, 2026-10-09) no repair changes an
# exercise after verification, so the registry names are bound exactly once
# before VERIFY, whatever the verifier refuses: a refused leaf is withheld, not
# rewritten, and a withheld exercise is never re-bound.


def _name_bindings(monkeypatch) -> list[bool]:
    calls: list[bool] = []
    real = candidate_pipeline.bind_media

    def counted(plan, rows, language, include_media=True):
        calls.append(include_media)
        return real(plan, rows, language, include_media=include_media)

    monkeypatch.setattr(candidate_pipeline, "bind_media", counted)
    return calls


def _refuse(path_of):
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        row = next(r for r in value["verdicts"] if path_of(r["claim_path"]))
        row.update(verdict="UNSUPPORTED", repairable=True, repair_instruction="Restate it from the case.")
        return value

    return verify


def test_a_withheld_prose_leaf_binds_no_name_again(monkeypatch):
    """Was: a prose repair binds no name again."""
    calls = _name_bindings(monkeypatch)
    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS,
        "verify_complete_artifact": _refuse(lambda path: path == "safety_alerts")})
    outcome = _run(provider)
    assert not outcome.repair_used and "safety_alerts" in outcome.withheld_paths, outcome.gates
    assert calls.count(False) == 1, calls  # before verification only
    assert calls.count(True) == 1, calls  # the media binding


def test_a_refused_registry_exercise_binds_no_name_again(monkeypatch):
    """Was: an exercise repair binds its names again (its input changed). A
    refused registry exercise is kept as a draft for the doctor (job f877d26c,
    gated before approval), unchanged, so there is nothing to bind again."""
    calls = _name_bindings(monkeypatch)
    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS,
        "verify_complete_artifact": _refuse(lambda path: path == "phases.0.exercises.0")})
    outcome = _run(provider)
    assert not outcome.repair_used, outcome.gates
    assert "phases.0.exercises.0" in outcome.exercise_drafts
    assert calls.count(False) == 1, calls


def test_which_paths_hold_exercises():
    from app.features.plan_generation.application.pipeline.registry_binding import touches_exercises

    held = ["phases", "phases.0", "phases.0.exercises", "phases.1.exercises.2", "phases.1.exercises.2.name"]
    free = ["phases.0.goal", "phases.0.exercises_note", "safety_alerts", "statements.3", "plan_metadata.start_date"]
    assert all(touches_exercises(p) for p in held)
    assert not any(touches_exercises(p) for p in free)
