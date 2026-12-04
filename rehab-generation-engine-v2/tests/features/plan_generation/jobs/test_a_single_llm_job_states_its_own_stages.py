"""OWNER EXPERIMENT (2026-10-16): a single_llm job's clinical stages are its own.

The arm runs prepare_case -> match_exercises -> the one request -> check_readiness
-> validate_prescriptions -> verify -> bind -> prepare_review. Its boundaries advance
in that order (check_readiness after the request is not a move backward), the three
stages it does not perform are recorded `skipped` with the stage that replaced
them when the job succeeds, and a three_stage job is unchanged.
"""

from datetime import timedelta

from app.features.plan_generation.application.job_truth import reconcile_clinical_stages
from app.features.plan_generation.infrastructure.clinical_stages import (
    EVENT_TYPE, SINGLE_LLM_NOT_PERFORMED, SINGLE_REQUEST_STAGE, advance_clinical_stage, clinical_stages,
    finish_clinical_stage,
)
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob

SINGLE_RUN = ("prepare_case", "match_exercises", SINGLE_REQUEST_STAGE, "check_readiness",
              "validate_prescriptions", "verify_complete_artifact", "bind_demonstrations", "prepare_review")
THREE_RUN = ("prepare_case", "assess_patient_context", "check_readiness", "match_exercises", "retrieve_evidence",
             "author_grounded_rehabilitation_plan", "validate_prescriptions", "verify_complete_artifact",
             "bind_demonstrations", "prepare_review")


def _seed(factory, now, job_id, strategy):
    with factory() as db:
        db.add(PlanGenerationJob(id=job_id, doctor_id=7, clinic_id=11, request_payload={}, request_hash="h",
                                 status="running", worker_id="w", created_at=now - timedelta(seconds=60),
                                 generation_strategy=strategy))
        db.add(PlanGenerationEvent(job_id=job_id, from_state="queued", to_state="running", event_type="enqueued",
                                   meta={"clinical_stage_contract": "ten-clinical-stages/v1"}))
        db.commit()


def _run(factory, job_id, steps):
    with factory() as db:
        for step in steps:
            advance_clinical_stage(db, job_id, step)
            db.commit()
        finish_clinical_stage(db, job_id, "succeeded")
        db.commit()
        rows = clinical_stages(db, job_id)
    return {row["id"]: row for row in rows}


def test_a_single_llm_job_records_its_own_order_and_names_what_it_did_not_perform(factory, now_utc):
    _seed(factory, now_utc, "single-job", "single_llm")
    rows = _run(factory, "single-job", SINGLE_RUN)
    assert all(rows[s]["state"] == "done" for s in SINGLE_RUN), {k: v["state"] for k, v in rows.items()}
    for stage in SINGLE_LLM_NOT_PERFORMED:
        assert rows[stage]["state"] == "skipped" and rows[stage]["started_at"] is None, rows[stage]
        assert rows[stage]["replaced_by"] == SINGLE_REQUEST_STAGE
    # The reconciler leaves a never-performed stage as the writer stated it.
    timeline = [{"stage": SINGLE_REQUEST_STAGE, "state": "complete"}, {"stage": "verify_complete_artifact", "state": "complete"}]
    out = {r["id"]: r for r in reconcile_clinical_stages(list(rows.values()), timeline, outcome="completed_four_language", status="succeeded")}
    assert out["assess_patient_context"]["state"] == "skipped" and out[SINGLE_REQUEST_STAGE]["state"] == "done"
    assert [r["id"] for r in rows.values() if r["state"] == "active"] == []


def test_a_three_stage_job_is_unchanged(factory, now_utc):
    _seed(factory, now_utc, "three-job", None)
    rows = _run(factory, "three-job", THREE_RUN)
    assert all(rows[s]["state"] == "done" for s in THREE_RUN)
    assert SINGLE_REQUEST_STAGE not in rows
    assert not any(r.get("replaced_by") for r in rows.values())
