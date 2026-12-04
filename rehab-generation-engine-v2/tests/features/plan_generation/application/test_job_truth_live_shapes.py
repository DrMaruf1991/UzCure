"""One owner of a job's stated condition, pinned to the shapes staging served.

Fixture: tests/fixtures/staging_20261013_job_projections.json, captured from
GET /plans/jobs/{id} on staging build 84d10aad (stage/state fields only).
706f: author call timed out (ledger `failed`), clinical_stages said `done`.
4df1: verify call completed (ledger `complete`), phases said verifying `pending`.
"""
import ast
import json
from pathlib import Path

from app.features.plan_generation.application.doctor_draft import JOB_LIMIT, draft_outcome
from app.features.plan_generation.application.generation_outcome import (
    STOPPED_TECHNICAL,
    technical_stop_record,
)
from app.features.plan_generation.application.job_truth import (
    reconcile_clinical_stages,
    self_check,
)
from app.features.plan_generation.domain.progress_steps import phases_for

ROOT = Path(__file__).resolve().parents[4]
LIVE = json.loads((ROOT / "tests/fixtures/staging_20261013_job_projections.json").read_text("utf-8"))["jobs"]
EN = LIVE["706fef891be04545b165ba250925fc2c"]
LATIN = LIVE["4df12bd49e0a49cb9caed676ffd1002a"]


def _state(rows, key, value):
    return next(row["state"] for row in rows if row[key] == value)


def _invariants(body):
    return {v["invariant"] for v in self_check(body)["violations"]}


def test_served_body_states_its_own_contradiction():
    assert "model_stage_done_without_completed_call" in _invariants(EN)
    assert {"terminal_job_phase_not_settled", "verify_completed_phase_not_done"} <= _invariants(LATIN)


def test_failed_author_call_is_never_a_done_stage():
    rows = reconcile_clinical_stages(EN["clinical_stages"], EN["stage_timeline"], outcome=EN["outcome"])
    assert _state(rows, "id", "author_grounded_rehabilitation_plan") == "stopped"
    assert _state(rows, "id", "assess_patient_context") == "done"
    assert "model_stage_done_without_completed_call" not in _invariants({**EN, "clinical_stages": rows})


def test_failed_call_on_a_non_stop_job_reads_failed():
    rows = reconcile_clinical_stages(EN["clinical_stages"], EN["stage_timeline"], outcome="draft_incomplete")
    assert _state(rows, "id", "author_grounded_rehabilitation_plan") == "failed"


def test_completed_verification_is_done_on_a_settled_job():
    phases = phases_for(LATIN["progress_step"], LATIN["status"], LATIN["stage_timeline"],
                        outcome=LATIN["outcome"], job_timeline=LATIN["stage_timeline"])
    assert [(p["id"], p["state"]) for p in phases] == [
        ("understanding", "done"), ("constructing", "done"), ("verifying", "done")]
    assert not _invariants({**LATIN, "phases": phases})


def test_settled_job_phase_without_a_call_is_skipped_and_failed_call_is_failed():
    timeline = [{"stage": "assess_patient_context", "state": "complete"},
                {"stage": "author_grounded_rehabilitation_plan", "state": "failed"}]
    phases = phases_for("done", "succeeded", timeline, outcome="draft_incomplete", job_timeline=timeline)
    assert [p["state"] for p in phases] == ["done", "failed", "skipped"]


def test_no_ledger_keeps_the_status_rule():
    phases = phases_for("done", "succeeded", (), outcome=None, job_timeline=())
    assert [p["state"] for p in phases] == ["done", "done", "done"]


def test_technical_stop_still_reads_as_a_stop():
    phases = phases_for(EN["progress_step"], EN["status"], EN["stage_timeline"],
                        outcome=EN["outcome"], job_timeline=EN["stage_timeline"])
    assert [p["state"] for p in phases] == ["done", "failed", "skipped"]


def test_clinical_hold_pending_phases_are_not_a_violation():
    body = {"status": "needs_clinician_input", "liveness": "terminal",
            "phases": [{"id": "understanding", "state": "done"}, {"id": "constructing", "state": "pending"},
                       {"id": "verifying", "state": "pending"}]}
    assert self_check(body)["consistent"] is True


def test_worker_marks_a_technical_stop_stopped():
    """The worker's actual prepare_review predicate, evaluated on the producer's value."""
    worker = ROOT / "app/features/plan_generation/jobs/worker.py"
    tree = ast.parse(worker.read_text(encoding="utf-8"))
    found = [kw.value for node in ast.walk(tree)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "report"
             and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == "prepare_review"
             for kw in node.keywords if kw.arg == "preceding_stopped"]
    assert len(found) == 1
    value = eval(compile(ast.Expression(found[0]), str(worker), "eval"),
                 {"_draft_outcome": draft_outcome(JOB_LIMIT), "STOPPED_TECHNICAL": STOPPED_TECHNICAL})
    assert value is True


def test_settled_draft_with_a_leftover_pending_entry_is_abandoned_not_an_operator_task():
    """706f live: checkpoint_pending_calls 1, ledger pending 0, status succeeded."""
    from app.features.plan_generation.application.dispatch_recovery_condition import project_dispatch_recovery

    summary = {"checkpoint_state": "observed", "checkpoint_pending_calls": 1}
    settled = project_dispatch_recovery(summary=summary, status="succeeded", error_code="GENERATION_DRAFT_JOB_LIMIT",
                                        pending_receipts=0)
    assert (settled["state"], settled["owner_action"]) == ("abandoned", "new_generation")
    # Unchanged neighbours: an active job is in flight; a failed one with no proof stays unresolved;
    # a settled job with a pending ledger receipt is still not abandoned.
    assert project_dispatch_recovery(summary=summary, status="running", error_code=None)["state"] == "in_flight"
    assert project_dispatch_recovery(summary=summary, status="failed", error_code=None)["state"] == "unresolved"
    assert project_dispatch_recovery(summary=summary, status="succeeded", error_code=None,
                                     pending_receipts=1)["state"] == "unresolved"


def test_job_bound_stop_is_not_transient():
    def stop(cause):
        return {"__meta": {"safety": {"doctor_draft": {"cause": cause}}}, "phases": []}
    job_limit = technical_stop_record(stop(JOB_LIMIT))
    service = technical_stop_record(stop("GENERATION_DRAFT_SERVICE_UNAVAILABLE"))
    assert job_limit is not None and job_limit[1] == "validation"
    assert service is not None and service[1] == "transient"


# Fable FABLE-AUDIT-2 C1-C3: the ledger decides a model stage before any status settlement.
def _rows(**states):
    order = ["prepare_case", "assess_patient_context", "check_readiness", "retrieve_evidence",
             "author_grounded_rehabilitation_plan", "verify_complete_artifact", "prepare_review"]
    return [{"id": stage, "state": states.get(stage, "pending")} for stage in order]


def _stage_state(rows, stage):
    return next(r["state"] for r in rows if r["id"] == stage)


def test_c1_a_completed_call_reopened_by_a_replay_and_swept_failed_reads_done():
    rows = _rows(prepare_case="done", assess_patient_context="failed")  # sweep settled the replayed interval
    timeline = [{"stage": "assess_patient_context", "state": "complete"}]
    out = reconcile_clinical_stages(rows, timeline, outcome=None, status="failed")
    assert _stage_state(out, "assess_patient_context") == "done"


def test_c2_a_cancelled_job_never_reads_a_completed_call_skipped_and_self_check_would_say_so():
    rows = _rows(assess_patient_context="active")
    timeline = [{"stage": "assess_patient_context", "state": "complete"}]
    out = reconcile_clinical_stages(rows, timeline, outcome=None, status="cancelled")
    assert _stage_state(out, "assess_patient_context") == "done"
    served = {"liveness": "terminal", "status": "cancelled", "stage_timeline": timeline,
              "clinical_stages": rows}
    served["clinical_stages"] = _rows(assess_patient_context="skipped")
    assert "completed_call_reported_not_done" in {v["invariant"] for v in self_check(served)["violations"]}


def test_c3_a_replay_left_stage_on_a_succeeded_job_is_settled_by_the_reader():
    rows = _rows(prepare_case="done", check_readiness="active", author_grounded_rehabilitation_plan="done",
                 prepare_review="done")
    out = reconcile_clinical_stages(rows, [], outcome="completed_four_language", status="succeeded")
    assert _stage_state(out, "check_readiness") == "done"  # a later stage reached done: the run passed it
    lone = reconcile_clinical_stages(_rows(prepare_case="done", check_readiness="active"), [],
                                     outcome="draft_incomplete", status="succeeded")
    assert _stage_state(lone, "check_readiness") == "stopped"  # nothing later: interrupted, never certified
    served = {"liveness": "terminal", "status": "succeeded", "clinical_stages": out}
    assert "terminal_job_stage_still_active" not in {v["invariant"] for v in self_check(served)["violations"]}


def test_a_running_job_is_never_settled_by_the_reader():
    rows = _rows(prepare_case="done", assess_patient_context="active")
    out = reconcile_clinical_stages(rows, [{"stage": "assess_patient_context", "state": "running"}],
                                    outcome=None, status="running")
    assert _stage_state(out, "assess_patient_context") == "active"


def test_the_self_check_contract_version_names_the_v2_rule_set():
    assert self_check({})["contract_version"] == "job-self-check/2"
