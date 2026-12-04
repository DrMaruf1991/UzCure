import copy
import hashlib
import json
from pathlib import Path
import pytest
from app.features.plan_generation.infrastructure.clinical_reason_recovery import (
    recover_reason,
    recover_stored_reason,
)
from app.features.plan_generation.application.candidate_runner import c4_hold
from app.features.plan_generation.api.routes import _clinical_result_view


def fixture():
    row = json.loads(
        (Path(__file__).parents[1] / "fixtures/clinical_hold_live_projection.json").read_text(
            encoding="utf-8"
        )
    )[1]
    old = row["findings"][0]["detail"]
    # Exact403-character paid answer proven in historical-hold-recovery-readonly.json.
    full = old + "ed."
    assert (
        hashlib.sha256(full.encode()).hexdigest()
        == "e58c52b6647a4683904c6646ad79772bc63277f9a26fabbf10493e047cc03ffd"
    )
    identity = {
        "job_id": "762eb7e3d59449e39891d6905ae426fb",
        "doctor_id": 7,
        "clinic_id": 9,
        "patient_id": 3,
        "request_hash": "request",
    }
    checkpoint = {
        "identity": {**identity, "contract": "candidate-checkpoint/v1"},
        "entries": {
            "assessment": {
                "stage": "assess_patient_context",
                "state": "complete",
                "call_id": 121,
                "prompt_sha": "prompt",
            }
        },
    }
    calls = [
        {
            "id": 121,
            "job_id": identity["job_id"],
            "stage": "assess_patient_context",
            "outcome": "completed",
            "prompt_sha": "prompt",
            "response_json": {"disposition_reason": full},
        }
    ]
    return row, identity, checkpoint, calls


def test_exact_live_400_prefix_recovers_full_paid_reason_without_mutation():
    row, identity, checkpoint, calls = fixture()
    original = copy.deepcopy(row)
    result = recover_reason(row, identity=identity, checkpoint=checkpoint, calls=calls)
    full = calls[0]["response_json"]["disposition_reason"]
    assert result["findings"][0]["detail"] == full
    assert any(x.endswith(full) for x in result["required_clinician_inputs"])
    assert c4_hold(_clinical_result_view(result))["reasons"][0]["detail"].endswith("unresolved.")
    assert result["uncertainty"] == row["uncertainty"]
    assert result["disposition"] == row["disposition"]
    assert row == original


@pytest.mark.parametrize(
    "change",
    [
        "wrong_job",
        "wrong_prompt",
        "wrong_stage",
        "failed",
        "timeout",
        "missing_checkpoint",
        "incomplete_checkpoint",
        "wrong_owner",
        "wrong_prefix",
        "ambiguous",
        "non400",
    ],
)
def test_unproven_sources_never_restore_text(change):
    row, identity, checkpoint, calls = fixture()
    if change == "wrong_job":
        calls[0]["job_id"] = "other"
    if change == "wrong_prompt":
        calls[0]["prompt_sha"] = "other"
    if change == "wrong_stage":
        calls[0]["stage"] = "verify"
    if change in ("failed", "timeout"):
        calls[0]["outcome"] = change
    if change == "missing_checkpoint":
        checkpoint = None
    if change == "incomplete_checkpoint":
        checkpoint["entries"]["assessment"]["state"] = "pending"
    if change == "wrong_owner":
        checkpoint["identity"]["clinic_id"] = 99
    if change == "wrong_prefix":
        calls[0]["response_json"]["disposition_reason"] = "different" * 60
    if change == "non400":
        row["findings"][0]["detail"] += "x"
    if change == "ambiguous":
        second = copy.deepcopy(calls[0])
        second["id"] = 122
        second["response_json"]["disposition_reason"] += " Extra sentence."
        calls.append(second)
        checkpoint["entries"]["second"] = {**checkpoint["entries"]["assessment"], "call_id": 122}
    assert recover_reason(row, identity=identity, checkpoint=checkpoint, calls=calls) == row


def test_noneligible_read_never_queries_and_read_failure_propagates():
    class Broken:
        def query(self, *args):
            raise RuntimeError("database unavailable")

    assert recover_stored_reason(
        Broken(), {"artifact_type": "plan"}, job_id="j", doctor_id=7, clinic_id=9
    ) == {"artifact_type": "plan"}
    row, *_ = fixture()
    with pytest.raises(RuntimeError, match="database unavailable"):
        recover_stored_reason(Broken(), row, job_id="j", doctor_id=7, clinic_id=9)


@pytest.mark.parametrize("kind", ["PRIVACY_FIELD_NOT_ALLOWED", "AUTHORIZATION_SCOPE"])
def test_privacy_and_access_exclusions_never_restore_reason(kind):
    row, identity, checkpoint, calls = fixture()
    row["findings"].append({"rule_kind": kind})
    assert recover_reason(row, identity=identity, checkpoint=checkpoint, calls=calls) == row


def test_scoped_missing_job_does_not_read_any_call():
    row, *_ = fixture()

    class ScopedMissing:
        queries = 0
        filters = []

        def query(self, *args):
            self.queries += 1
            return self

        def filter(self, *args):
            self.filters.extend(
                str(x.compile(compile_kwargs={"literal_binds": True})) for x in args
            )
            return self

        def one_or_none(self):
            return None

    db = ScopedMissing()
    assert recover_stored_reason(db, row, job_id="owned-job", doctor_id=71, clinic_id=93) == row
    assert db.queries == 1
    where = " ".join(db.filters)
    assert "plan_generation_jobs.id = 'owned-job'" in where
    assert "plan_generation_jobs.doctor_id = 71" in where
    assert "plan_generation_jobs.clinic_id = 93" in where
    assert "plan_generation_jobs.status = 'needs_clinician_input'" in where


def test_existing_public_hold_detail_recovers_same_reason():
    row, identity, checkpoint, calls = fixture()
    old = row["findings"][0]["detail"]
    row["hold"] = {
        "kind": "clinical",
        "reasons": [{"code": "model_proposed_disposition", "detail": "HOLD: " + old}],
    }
    result = recover_reason(row, identity=identity, checkpoint=checkpoint, calls=calls)
    assert (
        result["hold"]["reasons"][0]["detail"]
        == "HOLD: " + calls[0]["response_json"]["disposition_reason"]
    )
    assert row["hold"]["reasons"][0]["detail"] == "HOLD: " + old
