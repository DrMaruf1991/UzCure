"""Every review refusal names its own precondition as a machine reason (gap 2, v2-api-contract).

Before: approve, reject, edit and approve-and-activate raised every precondition as
JobNotApprovable with an English sentence, and the API answered 409
{code: JOB_NOT_APPROVABLE, message: <English>} for about forty distinct causes
(approval_use_case.py, canonical_plan_edit.py, activate_use_case.py,
activation_transaction.py, job_repo.py, plan_writer.py). The web client could only
print one generic line or the English text.

After: the outer code and status stay (409 JOB_NOT_APPROVABLE); the body adds
`reason`, `message` is that reason (never prose), and `details` holds machine values
only. The set is defined in domain/approval_refusals.py.

Each case drives the real branch: use cases over an in-memory job repository, the
infrastructure raise sites over their own query paths, and the HTTP envelope through
the real router (review_route_harness).
"""

from __future__ import annotations

import ast
import asyncio
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application import approval_use_case as approval
from app.features.plan_generation.domain import (
    ApprovalDecision,
    ApprovalDecisionKind,
    JobNotApprovable,
)
from tests.features.plan_generation.api import review_route_harness as harness

APP = Path(__file__).resolve().parents[4] / "app"


# ── the in-memory review world ─────────────────────────────────────────────


class _Jobs:
    def __init__(self, job, *, claim=True, update=1):
        self.job, self.claim, self.update = job, claim, update

    async def get(self, **_):
        return self.job

    async def claim_for_approval(self, **_):
        return self.claim

    async def update_result(self, **_):
        return self.update

    async def mark_rejected(self, **_):
        return None

    async def release_approval_claim(self, **_):
        return None


class _Writer:
    async def write_approved_plan(self, **_):  # never reached by a refusal
        raise AssertionError("a refused decision wrote a plan")


def _job(result="default", *, status="succeeded", edit_count=0, episode_status="open"):
    return SimpleNamespace(
        status=status,
        result=harness.plan() if result == "default" else result,
        edit_count=edit_count,
        episode_status=episode_status,
        output_language="en",
    )


def _meta(**sections):
    body = harness.plan()
    meta = body["__meta"]
    for key, value in sections.items():
        if key in ("artifact", "safety"):
            meta.setdefault(key, {}).update(value)
        else:
            meta[key] = value
    return body


def _needs_decision(body=None):
    """A plan whose one finding needs a decision: a contradiction between case
    facts the policy gate graded HOLD - a patient-safety concern named in the
    case (domain/review_gate). Its safety alerts need none (minimum safety
    layer, owner 2026-10-07). REWRITTEN 2026-10-11 (root G-A): the row was
    graded DOCTOR_ATTENTION and required only because its code was on a fixed
    list; the gate predicate requires the engine's stopping grade."""
    body = harness.plan() if body is None else body
    body["findings"] = [*(body.get("findings") or []), {
        "finding_id": "f-decide-1", "code": "FACT_CONTRADICTION", "claim_path": "plan_metadata.diagnosis_short",
        "outcome": "HOLD", "message_key": "finding.FACT_CONTRADICTION", "detail": "", "subject": "",
        "detail_language": "en"}]
    return body


def _alert_id(body):
    from app.features.plan_generation.domain.findings import findings_of

    return findings_of(body)[0]["finding_id"]


def _approve(job, *, expected=0, dispositions="ack", claim=True, **extra):
    from app.features.plan_generation.application.presentation_authority import active_contract
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
    if isinstance(job.result, dict) and active_contract(job.result) is None:
        job.result = current_presentations(job.result)
    contract = active_contract(job.result or {})
    if contract:
        extra.setdefault('expected_master_revision', contract[0]['revision'])
    if dispositions == "ack":
        result = job.result if isinstance(job.result, dict) else {}
        dispositions = (
            [{"finding_id": _alert_id(result), "disposition": "acknowledged"}]
            if result.get("safety_alerts")
            else []
        )
    decision = ApprovalDecision(
        job_id="job-1", doctor_id=7, clinic_id=11, kind=ApprovalDecisionKind.APPROVE,
        expected_edit_count=expected, finding_dispositions=tuple(dispositions), **extra,
    )
    return asyncio.run(approval.ApprovePlanUseCase(_Jobs(job, claim=claim), _Writer()).execute(decision))


def _edit(job, edited, *, expected=0, update=1, registry_lookup=None, selections=None):
    decision = ApprovalDecision(
        job_id="job-1", doctor_id=7, clinic_id=11, kind=ApprovalDecisionKind.EDIT,
        edited_result=edited, expected_edit_count=expected, registry_selections=selections or {},
        edited_language="en",
    )
    use_case = approval.EditPlanUseCase(_Jobs(job, update=update), registry_lookup=registry_lookup)
    return asyncio.run(use_case.execute(decision))


def _reject(job):
    decision = ApprovalDecision(job_id="job-1", doctor_id=7, clinic_id=11, kind=ApprovalDecisionKind.REJECT)
    return asyncio.run(approval.RejectPlanUseCase(_Jobs(job)).execute(decision))


def _refusal(call):
    with pytest.raises(JobNotApprovable) as refused:
        call()
    return refused.value


def _reason(call):
    return getattr(_refusal(call), "reason", None)


def _incomplete_remainder():
    """A d18 verified remainder (doctor_draft.PLAN_INCOMPLETE) whose phases verification removed."""
    body = _meta(artifact={"draft": {"cause": "GENERATION_DRAFT_PLAN_INCOMPLETE"}})
    body["phases"] = []
    return body


def _blank_phase_goal():
    """Isolate the goal refusal in an otherwise complete synthetic prescription."""
    body = harness.plan()
    body["phases"][0]["goal"] = " "
    return body


def _held_sentence_plan():
    """A reviewable authored sentence that VERIFY did not confirm, not an absent locale."""
    from app.features.plan_generation.application import plan_presentations as p
    from app.features.plan_generation.application.presentation_authority import active_contract
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations

    body = current_presentations(harness.plan())
    master, current = active_contract(body)
    pairs, fidelity = {}, {}
    for path, english in p._authored_texts(master).items():
        pairs[english] = {lang: current["presentations"][lang]["text_by_path"][path] for lang in p.LANGUAGES[1:]}
        fidelity[english] = {lang: True for lang in p.LANGUAGES[1:]}
    english = p._authored_texts(master)["phases.0.goal"]
    fidelity[english]["ru"] = False
    views = p.derive_presentations(master=master, requested="en", pairs=pairs, fidelity=fidelity)
    views["review"] = deepcopy(current["review"])
    body["__meta"].update(clinical_master=deepcopy(master), plan_presentations=views)
    return body


def _with_alert_dispositions(body, disposition):
    return [{"finding_id": _alert_id(body), "disposition": disposition}]


# ── approve: every precondition ApprovePlanUseCase checks ──────────────────────

APPROVE_CASES = {
    "WRONG_STATE": lambda: _approve(_job(status="running")),
    "ALREADY_APPROVED": lambda: _approve(_job(status="approved")),
    "PLAN_REJECTED": lambda: _approve(_job(status="rejected")),
    "NO_GENERATED_PLAN": lambda: _approve(_job(result=None)),
    "EPISODE_NOT_CURRENT": lambda: _approve(_job(episode_status="superseded")),
    "REVIEWED_REVISION_REQUIRED": lambda: _approve(_job(), expected=None),
    "STALE_REVISION": lambda: _approve(_job(edit_count=2), expected=1),
    "PLAN_INCOMPLETE": lambda: _approve(_job(_incomplete_remainder())),
    "DRAFT_HAS_NO_PLAN": lambda: _approve(_job(harness.plan(verdict="insufficient_information"))),
    "NO_EXERCISE": lambda: _approve(_job(harness.plan(phases=[{"phase_number": 1, "phase_name": "Early", "goal": "Walk", "exercises": []}]))),
    "REQUIRED_SECTION_BLANK": lambda: _approve(_job(_blank_phase_goal())),
    "PRESENTATION_TEXT_HELD": lambda: _approve(_job(_held_sentence_plan())),
    "ACUTE_REVIEW_UNDECIDED": lambda: _approve(_job(_meta(artifact={"safety_review": {"state": "ACUTE_ACTIVATION_REVIEW"}}))),
    "WATCHDOG_BLOCK": lambda: _approve(_job(_meta(watchdog={"release": "BLOCK", "checks": ["W-01"], "blocking": 1}))),
    "FINDING_DISPOSITION_MISSING": lambda: _approve(_job(_needs_decision()), dispositions=[]),
    "FINDING_STOPPED": lambda: _approve(_job(), dispositions=_with_alert_dispositions(harness.plan(), "stopped")),
    "FINDING_DISPOSITION_UNKNOWN_FINDING": lambda: _approve(_job(), dispositions=[{"finding_id": "not-in-plan", "disposition": "acknowledged"}]),
    "FINDING_DISPOSITION_DUPLICATE": lambda: _approve(_job(), dispositions=_with_alert_dispositions(harness.plan(), "acknowledged") * 2),
    "FINDING_DISPOSITION_INVALID": lambda: _approve(_job(), dispositions=_with_alert_dispositions(harness.plan(), "postponed")),
    # A disposition naming a finding an edit retired (its content changed), the finding in its place undecided.
    "FINDING_DISPOSITION_INVALIDATED": lambda: _approve(
        _job(_needs_decision(_meta(review_invalidations=[
            {"kind": "finding_disposition", "previous_finding_id": "retired0001", "finding_id": "f-decide-1"}]))),
        dispositions=[{"finding_id": "retired0001", "disposition": "acknowledged"}],
    ),
    "APPROVAL_CLAIM_REFUSED": lambda: _approve(_job(), claim=False),
}


@pytest.mark.parametrize("reason", sorted(APPROVE_CASES))
def test_approval_names_the_precondition_that_refused_it(reason):
    assert _reason(APPROVE_CASES[reason]) == reason


# ENGINE PROCESS STATES NEVER REFUSE APPROVAL (owner rule 2026-10-11, minimum
# safety layer; root G-B). These five reasons refused 4 of 4 staging plans
# (092c21f0, 8b29f360, bdd24020, 100cedf4) for the engine's own work states;
# they stay catalogued for stored refusals and nothing raises them. REWRITTEN:
# this file drove each of them as an approval refusal, which pinned the defect.
PROCESS_STATE_PLANS = {
    "TIMELINE_UNCONFIRMED": lambda: _meta(artifact={"timeline": {"state": "AWAITING_DOCTOR", "paths": ["plan_metadata.total_duration_weeks"]}}),
    "EXERCISE_DRAFT_UNCONFIRMED": lambda: _meta(artifact={"exercise_drafts": {"phases.0.exercises.0": {"registry_id": ""}}}),
    "DISCLOSURE_UNCONFIRMED": lambda: _meta(artifact={"disclosure_provenance": [{"claim_path": "plan_metadata.disclosures.0", "verification": "server_source_sentence"}]}),
    "SOURCE_PREPARATION_UNREVIEWED": lambda: _meta(safety={"source_preparation_notices": [{"code": "SOURCE_PREPARATION_REDACTION"}]}),
    "SELF_CHECK_UNREVIEWED": lambda: _meta(self_check={"ok": False, "violations": [{"code": "phase_count_mismatch"}]}),
}


@pytest.mark.parametrize("reason", sorted(PROCESS_STATE_PLANS))
def test_an_engine_process_state_never_refuses_approval(reason):
    with pytest.raises(AssertionError, match="a refused decision wrote a plan"):
        _approve(_job(PROCESS_STATE_PLANS[reason]()))  # the gate let it through to the writer


def test_a_refusal_names_what_the_doctor_must_resolve_as_machine_details():
    blank = _refusal(APPROVE_CASES["REQUIRED_SECTION_BLANK"])
    assert blank.details == {"paths": ["phases.0.goal"]}
    stale = _refusal(APPROVE_CASES["STALE_REVISION"])
    assert stale.details == {"current_revision": 2, "reviewed_revision": 1}
    missing = _refusal(APPROVE_CASES["FINDING_DISPOSITION_MISSING"])
    assert missing.details == {"finding_ids": ["f-decide-1"]}
    state = _refusal(APPROVE_CASES["PLAN_REJECTED"])
    assert state.details == {"status": "rejected"}


# ── reject and edit ─────────────────────────────────────────────────────────


def test_versioned_presentation_refusals_name_the_precondition():
    from tests.features.plan_generation.test_presentation_authority import versioned
    from app.features.plan_generation.application.presentation_authority import validate_master_edit
    assert _reason(lambda: _approve(_job(versioned()))) == "PRESENTATION_NOT_READY"
    assert _reason(lambda: validate_master_edit(versioned(), edited_language=None, expected_master_revision=None)) == "MASTER_EDIT_REQUIRED"
    assert _reason(lambda: validate_master_edit(versioned(), edited_language="ru", expected_master_revision=None)) == "STALE_MASTER_REVISION"
    assert _reason(lambda: validate_master_edit(versioned(), edited_language="en", expected_master_revision="stale")) == "STALE_MASTER_REVISION"


def _acute_plan():
    return _meta(artifact={"safety_review": {"state": "ACUTE_ACTIVATION_REVIEW", "concerns": []}})


def _edited(body=None, **metadata):
    edited = harness.plan() if body is None else body
    edited["plan_metadata"] = {**edited["plan_metadata"], **metadata}
    return edited


def _video_edit():
    edited = harness.plan()
    edited["phases"][0]["exercises"][0]["video_url"] = "https://videos.example.org/new.mp4"
    return edited


def _dose_time_edit():
    med = {"time": "Morning", "medication": "Paracetamol", "dose": "500 mg", "instructions": "",
           "duration": "5 days", "frequency": "daily", "notes": "", "dose_times": ["8am"]}
    return harness.plan(medication_schedule=[med])


def _medication_timing_edit(**change):
    med = {"time": "Morning", "medication": "SYNTHETIC-A", "dose": "documented", "instructions": "",
           "duration": "7 days", "frequency": "once daily", "notes": "", "dose_times": ["08:00"],
           "doses_per_day": 1, "interval_days": 1, "course_days": 7}
    reviewed = harness.plan(medication_schedule=[dict(med)])
    edited = harness.plan(medication_schedule=[dict(med, **change)])
    edited["plan_metadata"]["medication_timing_confirmed"] = (
        ["medication_schedule.0"] if "as_needed" in change else []
    )
    return reviewed, edited


EDIT_CASES = {
    "MEDICATION_TIMING_UNCONFIRMED": lambda: _edit(_job(_medication_timing_edit(course_days=14)[0]), _medication_timing_edit(course_days=14)[1]),
    "MEDICATION_TIMING_CONTRADICTORY": lambda: _edit(_job(_medication_timing_edit(as_needed=True)[0]), _medication_timing_edit(as_needed=True)[1]),
    "WRONG_STATE": lambda: _edit(_job(status="running"), harness.plan()),
    "EPISODE_NOT_CURRENT": lambda: _edit(_job(episode_status="closed"), harness.plan()),
    "STALE_REVISION": lambda: _edit(_job(edit_count=1), harness.plan(), expected=0),
    "EDIT_SCHEMA_INVALID": lambda: _edit(_job(), harness.plan(phases="not a list")),
    "DOSE_TIME_INVALID": lambda: _edit(_job(), _dose_time_edit()),
    "VIDEO_NOT_CONFIRMED": lambda: _edit(_job(), _video_edit()),
    "ACUTE_REVIEW_NOT_REQUIRED": lambda: _edit(_job(), _edited(acute_review_decision={"decision": "ACTIVATION_PERMITTED", "note": "Seen."})),
    "ACUTE_DECISION_INVALID": lambda: _edit(_job(_acute_plan()), _edited(_acute_plan(), acute_review_decision={"decision": "LATER"})),
    "ACUTE_NOTE_REQUIRED": lambda: _edit(_job(_acute_plan()), _edited(_acute_plan(), acute_review_decision={"decision": "ACTIVATION_PERMITTED", "note": " "})),
    "REGISTRY_SELECTION_UNAVAILABLE": lambda: _edit(_job(), harness.plan(), selections={"phases.0.exercises.0": "KNEE_001"}),
    "REGISTRY_EXERCISE_NOT_AVAILABLE": lambda: _edit(_job(), harness.plan(), selections={"phases.0.exercises.0": "KNEE_001"}, registry_lookup=lambda ids: {}),
    "SELECTION_POSITION_MISSING": lambda: _edit(_job(), harness.plan(), selections={"phases.4.exercises.0": "KNEE_001"}, registry_lookup=lambda ids: {"KNEE_001": object()}),
}


@pytest.mark.parametrize("reason", sorted(EDIT_CASES))
def test_an_edit_names_the_precondition_that_refused_it(reason):
    assert _reason(EDIT_CASES[reason]) == reason


@pytest.mark.parametrize(("code", "reason"), [(-3, "EPISODE_NOT_CURRENT"), (-2, "STALE_REVISION")])
def test_an_edit_refused_inside_the_write_names_its_reason(code, reason):
    assert _reason(lambda: _edit(_job(), harness.plan(), update=code)) == reason


def test_a_registry_selection_that_no_longer_forms_a_plan_names_its_reason(monkeypatch):
    from app.features.plan_generation.application import canonical_plan_edit

    def breaks_the_plan(edited, selections, rows, language):
        edited["phases"] = "broken"

    monkeypatch.setattr(canonical_plan_edit, "bind_doctor_registry_selections", breaks_the_plan)
    call = lambda: _edit(  # noqa: E731
        _job(), harness.plan(), selections={"phases.0.exercises.0": "KNEE_001"}, registry_lookup=lambda ids: {}
    )
    assert _reason(call) == "REGISTRY_SELECTION_INVALID_DRAFT"


def test_canonical_selection_positions_and_binding_name_their_reasons(monkeypatch):
    from app.features.plan_generation.application import canonical_plan_edit

    registry = {"KNEE_001": object()}
    not_an_exercise = {"phases": [{"phase_number": 1, "exercises": ["text"]}], "__meta": {}}
    assert _reason(lambda: canonical_plan_edit.bind_doctor_registry_selections(
        not_an_exercise, {"phases.0.exercises.0": "KNEE_001"}, registry, "en")) == "SELECTION_POSITION_INVALID"

    def unbindable(*args, **kwargs):
        raise ValueError("no instructions in this language")

    monkeypatch.setattr(canonical_plan_edit, "bind_media", unbindable)
    one = {"phases": [{"phase_number": 1, "exercises": [{"name": "Walk"}]}], "__meta": {}}
    assert _reason(lambda: canonical_plan_edit.bind_doctor_registry_selections(
        one, {"phases.0.exercises.0": "KNEE_001"}, registry, "en")) == "REGISTRY_SELECTION_UNBINDABLE"


def test_a_doctor_written_draft_that_is_not_a_plan_names_its_reason():
    reviewed = harness.plan(verdict="insufficient_information", abstention_reason="")
    edited = harness.plan(phases=[{"phase_number": 1}])
    call = lambda: approval._record_a_plan_the_doctor_wrote(reviewed, edited, doctor_id=7, revision=1)  # noqa: E731
    assert _reason(call) == "DOCTOR_PLAN_INCOMPLETE"


def test_reject_names_the_state_that_refused_it():
    assert _reason(lambda: _reject(_job(status="failed"))) == "WRONG_STATE"
    assert _reason(lambda: _reject(_job(status="approved"))) == "ALREADY_APPROVED"


# ── approve-and-activate ─────────────────────────────────────────────────────


class _Tx:
    def __init__(self, locked=(1, None)):
        self.locked = locked

    async def lock_job(self, decision):
        return self.locked

    async def replay(self, *a, **k):
        return None

    async def rollback(self):
        return None


def _activate(decision_expected=0, *, locked=(1, None), approved_patient=None):
    from app.features.plan_generation.application.activate_use_case import ApproveActivatePlanUseCase

    use_case = ApproveActivatePlanUseCase(_Jobs(_job()), _Writer(), _Tx(locked))
    if approved_patient is not None:
        async def approved(decision):
            return SimpleNamespace(patient_id=approved_patient, plan_id=5)

        use_case._approval.execute = approved
    decision = ApprovalDecision(
        job_id="job-1", doctor_id=7, clinic_id=11, kind=ApprovalDecisionKind.APPROVE,
        expected_edit_count=decision_expected,
    )
    return asyncio.run(use_case.execute(decision, expected_patient_id=1))


def test_activation_names_the_precondition_that_refused_it():
    assert _reason(lambda: _activate(None)) == "REVIEWED_REVISION_REQUIRED"
    assert _reason(lambda: _activate(locked=(2, None))) == "PATIENT_MISMATCH"
    assert _reason(lambda: _activate(approved_patient=9)) == "PATIENT_MISMATCH"


class _Query:
    def __init__(self, row):
        self.row = row

    def __getattr__(self, name):
        return lambda *a, **k: self

    def first(self):
        return self.row


class _Db:
    def __init__(self, row):
        self.row = row

    def query(self, *args):
        return _Query(self.row)


def _tx(row):
    from app.features.plan_generation.infrastructure.activation_transaction import SqlActivationTransaction

    return SqlActivationTransaction(_Db(row))


def _decision():
    return ApprovalDecision(job_id="job-1", doctor_id=7, clinic_id=11,
                            kind=ApprovalDecisionKind.APPROVE, expected_edit_count=0)


def test_the_activation_receipt_names_the_precondition_that_refused_it():
    receipt = SimpleNamespace(plan_id=5, request_digest="d", reviewed_edit_count=0,
                              version_number=1.0, activated_edit_count=0, job_id="job-1", patient_id=1)
    conflict = _tx(receipt)
    assert _reason(lambda: asyncio.run(conflict.replay(
        _decision(), patient_id=1, plan_id=5, request_digest="other"))) == "ACTIVATION_DECISION_CONFLICT"

    moved = _tx(receipt)
    moved._read_plan = lambda decision, **k: SimpleNamespace(version_number=2.0, activated_edit_count=0)
    assert _reason(lambda: asyncio.run(moved.replay(
        _decision(), patient_id=1, plan_id=5, request_digest="d"))) == "ACTIVATION_RECEIPT_MISMATCH"

    assert _reason(lambda: _tx(None)._read_plan(_decision(), patient_id=1, plan_id=5)) == "ACTIVATION_INCOMPLETE"


def test_the_receipt_read_names_a_moved_plan_version():
    receipt = SimpleNamespace(plan_id=5, reviewed_edit_count=0, version_number=1.0,
                              activated_edit_count=0, job_id="job-1", patient_id=1)
    tx = _tx(receipt)
    tx._read_plan = lambda decision, **k: SimpleNamespace(version_number=3.0, activated_edit_count=0)
    assert _reason(lambda: asyncio.run(tx.get(job_id="job-1", doctor_id=7, clinic_id=11))) == "ACTIVATION_RECEIPT_MISMATCH"


# ── the job repository's guarded writes and the writer's media recheck ───────────


def test_the_guarded_writes_name_the_race_they_lost(monkeypatch):
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo

    client, factory = harness.build(monkeypatch)
    harness.add_job(factory, job_id="decided", result=harness.plan(), status="approved")
    with factory() as db:
        repo = SqlJobRepo(db)
        assert _reason(lambda: asyncio.run(repo.mark_approved(
            job_id="decided", doctor_id=harness.DOCTOR_ID, clinic_id=harness.CLINIC_ID, plan_id=1))) == "APPROVAL_CLAIM_LOST"
        assert _reason(lambda: asyncio.run(repo.mark_rejected(
            job_id="decided", doctor_id=harness.DOCTOR_ID, clinic_id=harness.CLINIC_ID, rejection_reason=None))) == "WRONG_STATE"


def test_a_changed_video_review_names_its_reason(monkeypatch):
    from app.features.plan_generation.application import media_binding
    from app.features.plan_generation.infrastructure import registry_media_projection
    from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter

    before = harness.plan()
    exercise = before["phases"][0]["exercises"][0]
    exercise["video_url"] = "https://videos.example.org/a.mp4"
    # A video approval would PUBLISH: this plan's Doctor-confirmed asset. An
    # unconfirmed address is never published, so stripping it is no review
    # change (media_binding.published_media_change; candidate04 deadlock).
    before.setdefault("__meta", {})["confirmed_media"] = {"phases.0.exercises.0": {
        "asset_id": "asset-1", "url": exercise["video_url"],
        "exercise_fingerprint": media_binding.exercise_fingerprint(exercise)}}
    after = harness.plan()
    monkeypatch.setattr(registry_media_projection, "current_registry_media_records", lambda db, result, lock: {})
    # No registry_media_review stub: with no current records it is never called, and patching the
    # source module leaked into catalogue_candidate_admission, which binds it by name at its first
    # import (inside this call): 15 later media tests then saw every review as None.
    monkeypatch.setattr(media_binding, "project_media_authority", lambda result, current=None: after)
    writer = SqlPlanWriter(SimpleNamespace())
    assert _reason(lambda: writer._prepare_media_authority(before)) == "MEDIA_REVIEW_CHANGED"


# ── the HTTP envelope: the outer code and status stay, the reason is the message ──


@pytest.fixture
def api(monkeypatch):
    return harness.build(monkeypatch)


def test_the_api_answers_409_job_not_approvable_with_the_reason_as_its_message(api):
    client, factory = api
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
    # REWRITTEN 2026-10-11 (root G-B): a failed self-check no longer refuses
    # approval; the envelope is driven by a finding graded HOLD instead.
    harness.add_job(factory, job_id="checked", result=current_presentations(_needs_decision()))
    job = client.get("/api/plans/jobs/checked").json()
    response = client.post(
        "/api/plans/jobs/checked/approve",
        json={"expected_edit_count": job["edit_count"], "expected_master_revision": job["result"]["__meta"]["presentation"]["master_revision"], "finding_dispositions": []},
    )
    assert response.status_code == 409, response.text
    assert response.json() == {
        "code": "JOB_NOT_APPROVABLE",
        "reason": "FINDING_DISPOSITION_MISSING",
        "message": "FINDING_DISPOSITION_MISSING",
        "details": {"finding_ids": ["f-decide-1"]},
    }


def test_an_edit_refusal_carries_its_paths_in_details_not_in_prose(api):
    client, factory = api
    harness.add_job(factory, job_id="dose", result=harness.plan())
    job = client.get("/api/plans/jobs/dose").json()
    response = client.post(
        "/api/plans/jobs/dose/edit",
        json={"edited_result": {**job["result"], **{"medication_schedule": _dose_time_edit()["medication_schedule"]}},
              "expected_edit_count": job["edit_count"], "edited_language": "en"},
    )
    assert response.status_code == 409, response.text
    body = response.json()
    assert (body["code"], body["reason"], body["message"]) == ("JOB_NOT_APPROVABLE", "DOSE_TIME_INVALID", "DOSE_TIME_INVALID")
    assert body["details"] == {"paths": ["medication_schedule.0.dose_times.0"]}


# ── the set is complete and defined in one place ───────────────────────────────


def _raise_sites():
    for path in sorted(APP.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) == "JobNotApprovable":
                yield path.relative_to(APP.parent).as_posix(), node


def test_every_refusal_in_the_engine_names_a_catalogued_reason():
    sites = list(_raise_sites())
    assert len(sites) >= 30, "the AST walk lost the raise sites"
    # Every raise passes reason=...; JobNotApprovable.__init__ refuses a value
    # outside ApprovalRefusal, so a named reason is a catalogued one.
    unnamed = [f"{path}:{node.lineno}" for path, node in sites if not any(k.arg == "reason" for k in node.keywords)]
    assert unnamed == []
    with pytest.raises(ValueError):
        JobNotApprovable("x", reason="NOT_A_CATALOGUED_REASON")


def test_every_catalogued_reason_is_driven_by_a_test_here():
    from app.features.plan_generation.domain.approval_refusals import REASONS

    source = Path(__file__).read_text(encoding="utf-8")
    undriven = [reason for reason in REASONS if reason != "UNSPECIFIED" and f'"{reason}"' not in source]
    assert undriven == []
