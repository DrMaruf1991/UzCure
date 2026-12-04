"""A terminal job states no running stage (staging 47e0, engine 4a69ef3).

47e0 was reclaimed 7 times and failed by the deadline sweep with
check_readiness, retrieve_evidence and verify_complete_artifact still `active`;
its served self_check said consistent. Writer: the sweep settles the clinical
projection and every open stage is closed. Reader: rows written before this
read as the writer now records them, and self_check names the contradiction.
"""
import json
from datetime import timedelta
from pathlib import Path

from app.features.plan_generation.application.job_truth import reconcile_clinical_stages, self_check
from app.features.plan_generation.infrastructure.clinical_stages import EVENT_TYPE, clinical_stages
from app.features.plan_generation.infrastructure.job_deadline import expire_due_jobs
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob

ROOT = Path(__file__).resolve().parents[4]
LIVE = json.loads((ROOT / "tests/fixtures/staging_20261013_job_projections.json").read_text("utf-8"))["jobs"]
RU = LIVE["47e0ec6413b7413c9197162ef6346c34"]
OPEN = ("check_readiness", "retrieve_evidence", "verify_complete_artifact")


def _seed_running_with_open_stages(factory, now):
    with factory() as db:
        db.add(PlanGenerationJob(id="ru-job", doctor_id=7, clinic_id=11, request_payload={}, request_hash="h",
                                 status="running", worker_id="w", created_at=now - timedelta(seconds=300),
                                 generation_deadline_at=now - timedelta(seconds=10)))
        db.add(PlanGenerationEvent(job_id="ru-job", from_state="queued", to_state="running", event_type="enqueued",
                                   meta={"clinical_stage_contract": "ten-clinical-stages/v1"}))
        for stage, state in (("prepare_case", "active"), ("prepare_case", "done"), ("check_readiness", "active"),
                             ("retrieve_evidence", "active"), ("verify_complete_artifact", "active")):
            db.add(PlanGenerationEvent(job_id="ru-job", from_state="running", to_state="running",
                                       event_type=EVENT_TYPE, meta={"stage": stage, "state": state}))
        db.commit()


def test_the_deadline_sweep_closes_every_open_stage(factory, now_utc):
    _seed_running_with_open_stages(factory, now_utc)
    with factory() as db:
        assert expire_due_jobs(db, now=now_utc) == ["ru-job"]
        db.commit()
        states = {row["id"]: row["state"] for row in clinical_stages(db, "ru-job")}
    assert [stage for stage, state in states.items() if state == "active"] == []
    assert all(states[stage] == "failed" for stage in OPEN), states
    assert states["prepare_case"] == "done"


def test_the_live_47e0_shape_states_its_contradiction_and_reads_settled():
    served = {**RU, "liveness": "terminal"}
    assert "terminal_job_stage_still_active" in {v["invariant"] for v in self_check(served)["violations"]}
    rows = reconcile_clinical_stages(RU["clinical_stages"], RU["stage_timeline"], outcome=RU["outcome"], status=RU["status"])
    assert [r["id"] for r in rows if r["state"] == "active"] == []
    settled = {**served, "clinical_stages": rows}
    assert "terminal_job_stage_still_active" not in {v["invariant"] for v in self_check(settled)["violations"]}
