"""A doctor edit changes the plan, not the server's record of how it was made.

`POST /plans/jobs/{id}/edit` replaces `result_json` with the object the client
sent, and the client sends back the whole result it was rendering — `__meta`
included. So the server's own audit block was caller-supplied from the first
edit onward, and three things that nothing else can rebuild rode on it:

  * `__meta.exercise_provenance`, which the plan writer uses to bind each
    exercise to its registry id and canonical video (a missing entry persists as
    an invented exercise with no media);
  * `__meta.safety.pipeline`, which is the ONLY thing naming the pipeline that
    wrote the plan and therefore decides whether the candidate delivery gate
    applies to it at all;
  * `__meta.safety.artifact_signature` and `media_bindings`, which are what that
    gate is about.

The read projection also strips operator-only telemetry before the screen sees
it, so a perfectly faithful client round trip DESTROYED model, provider, token
counts and cost on the first edit.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application.approval_use_case import EditPlanUseCase
from app.features.plan_generation.domain import (
    ApprovalDecision,
    ApprovalDecisionKind,
)
from tests.features.plan_generation.api.current_plan_fixture import edit_fields
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations


def _plan(**extra):
    """A plan in the shape layer 2 authors, synthesised from the real schema.

    Built rather than hand-written so a change to the delivered contract cannot
    leave this fixture quietly invalid — which is what these tests would then be
    asserting about.
    """
    from tests.bench.candidate_hooks import delivered_plan

    return {**delivered_plan(["EX-1"]), **extra}


_SERVER_META = {
    "safety": {"pipeline": "three-layer", "artifact_signature": "a" * 64},
    "exercise_provenance": [
        {"phase_number": 1, "index": 0, "name": "heel slide", "exercise_id": "EX-1"}
    ],
    "model": "a-model",
    "estimated_cost_usd": 1.23,
}


class _Job:
    def __init__(self, result):
        self.status = "succeeded"
        self.result = result


class _Jobs:
    def __init__(self, stored):
        self._job = _Job(stored)
        self.written = None

    async def get(self, **_):
        return self._job

    async def update_result(
        self, *, job_id, doctor_id, clinic_id, result, expected_edit_count=None, counts_as_edit=True
    ):
        self.written = result
        return 1


def _edit(stored, edited):
    """The doctor's edit as production makes it: the stored plan carries its
    English master and four current presentations (candidate_pipeline), and the
    edit names the English view it was made in and that master's revision
    (rec-web masterEditFields). A result an edit already wrote keeps the master
    that edit made."""
    from app.features.plan_generation.application.presentation_authority import active_contract

    jobs = _Jobs(stored if active_contract(stored) is not None else current_presentations(stored))
    asyncio.run(
        EditPlanUseCase(jobs).execute(
            ApprovalDecision(
                job_id="job-1",
                doctor_id=9,
                clinic_id=3,
                kind=ApprovalDecisionKind.EDIT,
                edited_result=edited,
                **edit_fields(jobs._job.result),
            )
        )
    )
    return jobs.written


def test_an_edit_keeps_the_servers_record_of_how_the_plan_was_made():
    stored = _plan(__meta=_SERVER_META)
    # What the screen renders and sends back: operator-only telemetry already
    # stripped by `_clinical_result_view`, safety kept.
    client_meta = {
        "safety": {"pipeline": "three-layer", "artifact_signature": "a" * 64},
        "exercise_provenance": _SERVER_META["exercise_provenance"],
    }
    edited = _plan(__meta=client_meta)
    edited["plan_metadata"]["diagnosis_short"] = "revised diagnosis"

    written = _edit(stored, edited)

    # The doctor's change is taken exactly as sent.
    assert written["plan_metadata"]["diagnosis_short"] == "revised diagnosis"
    # The telemetry a faithful round trip would have destroyed survives.
    assert written["__meta"]["model"] == "a-model"
    assert written["__meta"]["estimated_cost_usd"] == 1.23


def test_a_client_cannot_rewrite_the_artifact_signature_through_an_edit():
    """The signature is what the delivery gate is ABOUT. A caller that can set
    it can approve one artifact and deliver another."""
    stored = _plan(__meta=_SERVER_META)
    edited = _plan(__meta={"safety": {"pipeline": "three-layer", "artifact_signature": "f" * 64}})

    written = _edit(stored, edited)

    assert written["__meta"]["safety"]["artifact_signature"] == "a" * 64


def test_a_client_cannot_drop_the_pipeline_identity_that_gates_delivery():
    """Without `pipeline`, a three-layer plan travels the delivery path as if it
    were an incumbent one — no signature, no media bindings, no gate."""
    from app.features.plan_generation.infrastructure.plan_writer import (
        candidate_safety_block,
    )

    stored = _plan(__meta=_SERVER_META)
    written = _edit(stored, _plan())  # the client sent no __meta at all

    assert candidate_safety_block(written) is not None
    assert written["__meta"]["safety"]["pipeline"] == "three-layer"


def test_the_registry_provenance_sidecar_survives_an_edit():
    """`to_api_dict` strips `exercise_id` from the public phases, so this sidecar
    is the only path by which a registry exercise keeps its id and its canonical
    video through approval."""
    stored = _plan(__meta=_SERVER_META)
    written = _edit(stored, _plan())

    assert written["__meta"]["exercise_provenance"][0]["exercise_id"] == "EX-1"


def test_a_result_that_never_had_a_server_record_does_not_gain_one():
    """The restore is a restore. A client-invented `__meta` is not the server's:
    a plan the server never recorded a pipeline for does not gain the one the
    client claims (its only server record is the master and presentations)."""
    written = _edit(_plan(), _plan(__meta={"safety": {"pipeline": "three-layer"}}))
    assert "safety" not in written["__meta"]


def test_an_edit_that_fails_schema_validation_writes_nothing():
    jobs = _Jobs(current_presentations(_plan(__meta=_SERVER_META)))
    from app.features.plan_generation.domain import JobNotApprovable

    with pytest.raises(JobNotApprovable) as refused:
        asyncio.run(
            EditPlanUseCase(jobs).execute(
                ApprovalDecision(
                    job_id="job-1",
                    doctor_id=9,
                    clinic_id=3,
                    kind=ApprovalDecisionKind.EDIT,
                    edited_result={"phases": []},
                    **edit_fields(jobs._job.result),
                )
            )
        )
    # Refused for its schema, not for a missing edit language.
    assert refused.value.reason == "EDIT_SCHEMA_INVALID"
    assert jobs.written is None
