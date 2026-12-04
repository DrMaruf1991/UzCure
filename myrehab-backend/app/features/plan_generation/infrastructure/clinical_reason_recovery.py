"""Read-only recovery of the legacy 400-character clinical rationale truncation."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping, Sequence


def eligible_reason(assessment: Any) -> list[str]:
    if (
        not isinstance(assessment, Mapping)
        or assessment.get("artifact_type") != "clinical_context_assessment"
    ):
        return []
    findings = assessment.get("findings") or []
    if any(
        isinstance(row, Mapping)
        and str(row.get("rule_kind") or row.get("kind") or "").startswith(
            ("PRIVACY_", "AUTHORIZATION_")
        )
        for row in findings
    ):
        return []
    return [
        row["detail"]
        for row in assessment.get("findings") or []
        if isinstance(row, Mapping)
        and row.get("rule_kind") == "MODEL_PROPOSED_DISPOSITION"
        and isinstance(row.get("detail"), str)
        and len(row["detail"]) == 400
    ]


def recover_reason(
    assessment: Mapping[str, Any],
    *,
    identity: Mapping[str, Any],
    checkpoint: Any,
    calls: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Restore only an exactly matched response from the same completed checkpoint."""
    result = deepcopy(dict(assessment))
    old_reasons = eligible_reason(assessment)
    if not old_reasons or not isinstance(checkpoint, Mapping):
        return result
    owner = checkpoint.get("identity")
    if not isinstance(owner, Mapping) or owner.get("contract") != "candidate-checkpoint/v1":
        return result
    if any(owner.get(key) != value for key, value in identity.items()):
        return result
    entries = checkpoint.get("entries")
    if not isinstance(entries, Mapping):
        return result
    proved: set[str] = set()
    for entry in entries.values():
        if (
            not isinstance(entry, Mapping)
            or entry.get("state") != "complete"
            or entry.get("stage") != "assess_patient_context"
        ):
            continue
        if not entry.get("prompt_sha") or not isinstance(entry.get("call_id"), int):
            continue
        for call in calls:
            if (
                call.get("id") != entry["call_id"]
                or call.get("job_id") != identity["job_id"]
                or call.get("stage") != entry["stage"]
                or call.get("outcome") != "completed"
                or call.get("prompt_sha") != entry["prompt_sha"]
            ):
                continue
            response = call.get("response_json")
            reason = response.get("disposition_reason") if isinstance(response, Mapping) else None
            if isinstance(reason, str) and len(reason.strip()) > 400:
                proved.add(reason.strip())
    for old in old_reasons:
        matches = [reason for reason in proved if reason.startswith(old)]
        if len(matches) != 1:
            continue
        full = matches[0]
        for finding in result.get("findings") or []:
            if (
                isinstance(finding, dict)
                and finding.get("rule_kind") == "MODEL_PROPOSED_DISPOSITION"
                and finding.get("detail") == old
            ):
                finding["detail"] = full
                prefix = f"The assessment proposed {finding.get('subject') or ''}: "
                result["required_clinician_inputs"] = [
                    prefix + full if value == prefix + old else value
                    for value in result.get("required_clinician_inputs") or []
                ]
        hold = result.get("hold")
        if isinstance(hold, dict):
            for reason in hold.get("reasons") or []:
                if isinstance(reason, dict) and reason.get("code") == "model_proposed_disposition":
                    for prefix in ("HOLD: ", "BLOCK: ", "Clinical review required: "):
                        if reason.get("detail") == prefix + old:
                            reason["detail"] = prefix + full
    return result


def recover_stored_reason(
    db: Any, assessment: Mapping[str, Any], *, job_id: str, doctor_id: int, clinic_id: int
) -> dict[str, Any]:
    """Extra reads only for legacy held artifacts; no update/commit or provider call.

    Errors propagate instead of returning a fabricated successful recovery.
    Authorization is enforced again on the source job before reading call data.
    """
    if not eligible_reason(assessment):
        return dict(assessment)
    from app.models.plan_generation_job import PlanGenerationJob
    from app.models.plan_generation_call import PlanGenerationCall

    row = (
        db.query(
            PlanGenerationJob.patient_id,
            PlanGenerationJob.request_hash,
            PlanGenerationJob.candidate_checkpoint_json,
        )
        .filter(
            PlanGenerationJob.id == job_id,
            PlanGenerationJob.doctor_id == doctor_id,
            PlanGenerationJob.clinic_id == clinic_id,
            PlanGenerationJob.status == "needs_clinician_input",
        )
        .one_or_none()
    )
    if row is None:
        return dict(assessment)
    checkpoint = row.candidate_checkpoint_json
    entries = checkpoint.get("entries", {}) if isinstance(checkpoint, Mapping) else {}
    call_ids = (
        [
            value["call_id"]
            for value in entries.values()
            if isinstance(value, Mapping)
            and value.get("stage") == "assess_patient_context"
            and value.get("state") == "complete"
            and isinstance(value.get("call_id"), int)
        ]
        if isinstance(entries, Mapping)
        else []
    )
    if not call_ids:
        return dict(assessment)
    calls = (
        db.query(
            PlanGenerationCall.id,
            PlanGenerationCall.job_id,
            PlanGenerationCall.stage,
            PlanGenerationCall.outcome,
            PlanGenerationCall.prompt_sha,
            PlanGenerationCall.response_json,
        )
        .filter(
            PlanGenerationCall.job_id == job_id,
            PlanGenerationCall.id.in_(call_ids),
            PlanGenerationCall.stage == "assess_patient_context",
            PlanGenerationCall.outcome == "completed",
        )
        .all()
    )
    return recover_reason(
        assessment,
        identity={
            "job_id": job_id,
            "doctor_id": doctor_id,
            "clinic_id": clinic_id,
            "patient_id": row.patient_id,
            "request_hash": row.request_hash,
        },
        checkpoint=checkpoint,
        calls=[dict(call._mapping) for call in calls],
    )
