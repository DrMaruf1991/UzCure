"""What has to be true before a rehabilitation plan reaches a patient.

The three layers produce a candidate. A candidate is not a plan: between the
two sit a doctor who reads it, may edit it, confirms the media, and says yes —
and that yes has to be about the artifact the patient will actually receive,
not about an earlier version of it.

This module is the last deterministic control in the chain and it holds four
rules, none of which a model may take part in:

* only an APPROVED artifact is deliverable;
* the approval must name the signature of the artifact being delivered, so an
  edit after approval invalidates the approval rather than riding it;
* an artifact the pipeline held or blocked is never deliverable, whatever state
  a caller claims for it;
* a media answer is a decision about this artifact: a demonstration the
  doctor confirmed, or the acceptance of its absence. An unanswered media
  question never blocks (RG-5, decided): approval closed it as approved
  without a video and the exercise carries none, so nothing unconfirmed
  reaches the patient.

Everything here is a comparison of values the server holds. There is no clinical
judgement in this file and there must never be: whether a plan is GOOD is the
doctor's decision, and this only enforces that the decision was made about this
artifact.
"""

from __future__ import annotations

import hmac
import json
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

# The states an artifact can be in on its way to a patient. Ordered by how far
# it has travelled; nothing skips forward.
ARTIFACT_STATES: tuple[str, ...] = (
    "AWAITING_DOCTOR_REVIEW",
    "APPROVED",
    "DELIVERED",
)

# Media states that ask the doctor a question. BOUND needs nothing (the
# registry supplied the reviewed video) and NOT_REQUIRED needs nothing (the
# movement wants no demonstration). Only the third state asks, and since RG-5
# its answer never gates delivery: an unanswered one is delivered without a
# video; only an answer that decides nothing is refused.
MEDIA_STATES_NEEDING_CONFIRMATION: frozenset[str] = frozenset({"DOCTOR_MAY_ADD"})

# Paths a doctor edit may NEVER write. Media bindings are the server's record of
# what the registry held; an edit that could rewrite them could flip
# DOCTOR_MAY_ADD to BOUND with any URL, which ERASES the question rather than
# answering it and walks straight past the ingest, preview and confirm workflow.
# The signature is server-computed, and the approval fields are the record of a
# decision rather than content to edit.
SERVER_OWNED_PREFIXES: tuple[str, ...] = (
    "media_bindings",
    "artifact_signature",
    "approval_state",
    "approved_by",
    "approved_at",
    "verdicts",
    "evidence_pack",
    "policy_version",
    "policy_hash",
    "disposition",
    "subject",
)


@dataclass(frozen=True)
class DoctorApproval:
    """One doctor, one artifact, one moment.

    `artifact_signature` is what makes this an approval OF something rather than
    a flag on a row. Without it, "approved" survives any later edit.
    """

    doctor_id: int
    artifact_signature: str
    approved_at: str
    # Media the doctor supplied or explicitly accepted as absent, keyed by the
    # claim path the binding named.
    media_confirmations: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class DeliveryDecision:
    permitted: bool
    reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {"permitted": self.permitted, "reasons": list(self.reasons)}


def may_deliver(
    artifact: Mapping[str, Any] | None,
    approval: DoctorApproval | None,
    *,
    subject: Mapping[str, Any] | None = None,
    recompute: Any = None,
) -> DeliveryDecision:
    """Whether this artifact may go to this patient, and every reason it may not.

    Returns ALL the reasons rather than the first: a caller fixing one problem
    should not have to ask again to discover the next, and an operator reading a
    refusal should see the whole picture.

    `recompute` is the signing function. It is not optional in effect: without
    it this compares two strings the caller supplied and can be satisfied by
    anyone who sets both. It defaults to the pipeline's own signer and is a
    parameter only so a test can substitute one.

    `subject` is who the caller believes this plan is for. When given, it must
    match the subject the artifact was authored and signed with, so an approval
    cannot be carried from one patient to another.
    """
    reasons: list[str] = []

    if artifact is None:
        return DeliveryDecision(False, ("there is no artifact",))

    # THE PIPELINE'S OWN VERDICT COMES FIRST.
    #
    # Every holding branch used to set a disposition and then fall through to
    # build a signed artifact anyway, and this function was never shown it. A
    # plan whose every claim the adjudicator CONTRADICTED could be approved and
    # delivered. The pipeline no longer emits an artifact for a held run, and
    # this refuses one regardless — two locks, because the first was written
    # down once before and was not there.
    disposition = str(artifact.get("disposition") or "")
    if disposition != "PROCEED":
        reasons.append(
            f"the generation did not proceed ({disposition or 'no disposition recorded'})"
        )

    state = str(artifact.get("approval_state") or "")
    if state != "APPROVED":
        reasons.append(f"artifact state is {state or 'unset'!r}, not APPROVED")

    signature = str(artifact.get("artifact_signature") or "")
    if not signature:
        reasons.append("the artifact carries no signature")
    else:
        # A SIGNATURE NOBODY RECOMPUTES IS A STRING.
        #
        # This compared the approval's copy against the artifact's copy and
        # never asked whether either described the CONTENT. Change a dose to
        # 300 reps, empty the red flags, inject a video, leave the signature
        # field alone: both strings still matched and delivery was permitted.
        # The whole control rested on every mutation path voluntarily
        # re-signing, which nothing enforced.
        # Verified by `signature_matches` (keyed HMAC, constant time; audit
        # R8). A caller-supplied `recompute` is honoured for tests only.
        signer = recompute
        if recompute is None:
            from app.features.plan_generation.application.pipeline.plan_body import (
                signature_matches,
            )

            matches = signature_matches(dict(artifact), signature)
        else:
            matches = hmac.compare_digest(str(signer(dict(artifact))), signature)
        if not matches:
            reasons.append("the artifact does not match its own signature")

    if subject is not None:
        carried = artifact.get("subject") or {}
        if not carried:
            reasons.append("the artifact names no patient")
        elif dict(carried) != dict(subject):
            reasons.append("the artifact was authored for a different patient")

    # A SAFETY SECTION THE VERIFIER EMPTIED MUST BE WRITTEN BEFORE A PATIENT
    # SEES THE PLAN. Withholding an unsupported safety sentence lets the doctor
    # keep the rest of a sound draft (staging job 7b339519, 2026-09-07); it must
    # not let an empty safety-alert section reach a patient.
    #
    # WHERE THIS IS ENFORCED (ledger C2-2): at APPROVAL
    # (approval_use_case.blank_required_fields refuses an empty
    # DOCTOR_COMPLETABLE_SECTIONS section), before any delivery exists. The
    # production delivery caller passes plan_writer.delivery_view, which
    # carries the phases only and no `withheld` list, so the check below acts
    # only when a caller hands over the full artifact; it is not a second lock
    # on the delivery path.
    from .candidate_pipeline import DOCTOR_COMPLETABLE_SECTIONS

    body = artifact.get("plan")
    withheld = {
        str(path) for path in (artifact.get("withheld") or artifact.get("withheld_paths") or [])
    }
    if isinstance(body, Mapping) and withheld:
        for section in sorted(DOCTOR_COMPLETABLE_SECTIONS):
            if not any(path == section or path.startswith(section + ".") for path in withheld):
                continue
            value = body.get(section)
            empty = (
                (isinstance(value, list) and not value)
                or (isinstance(value, str) and not value.strip())
                or value is None
            )
            if empty:
                reasons.append(
                    f"plan.{section} was withheld by verification and is empty; the doctor must write "
                    "it before this plan is delivered"
                )

    if approval is None:
        reasons.append("no doctor approved this artifact")
    else:
        if not approval.artifact_signature:
            reasons.append("the approval names no artifact")
        elif signature and not hmac.compare_digest(
            str(approval.artifact_signature), signature
        ):
            # THE ARTIFACT CHANGED AFTER IT WAS APPROVED.
            #
            # This is the case the signature exists for. An edit to a dose, a
            # swapped video, a claim added back in — any of them produces a
            # different artifact, and the doctor did not approve that one.
            reasons.append(
                "the approval is for a different artifact "
                f"({approval.artifact_signature[:12]} != {signature[:12]})"
            )
        if not approval.doctor_id:
            reasons.append("the approval names no doctor")

    reasons.extend(_unconfirmed_media(artifact, approval))

    return DeliveryDecision(not reasons, tuple(reasons))


def _unconfirmed_media(artifact: Mapping[str, Any], approval: DoctorApproval | None) -> list[str]:
    """Media answers that are not a decision about this artifact.

    A DOCTOR_MAY_ADD binding is a question put to the doctor. A MEDIA QUESTION
    NEVER BLOCKS (RG-5, OM-72, F18, HX L-30; decided): an unanswered one was
    closed at approval as approved without a video, and the exercise carries
    no video, so it is delivered without one. What still refuses is an answer
    that decides nothing: one that is neither a media answer nor the
    acceptance, and an answer to a question nobody asked.
    """
    confirmations = dict(approval.media_confirmations) if approval else {}
    asked = {
        str(binding.get("claim_path") or "")
        for binding in artifact.get("media_bindings") or []
        if isinstance(binding, dict)
        and str(binding.get("media_state") or "") in MEDIA_STATES_NEEDING_CONFIRMATION
    }
    pending: list[str] = []
    for path in sorted(asked):
        answer = str(confirmations.get(path) or "").strip()
        if not answer:
            continue  # closed without a video at approval (RG-5); not a refusal
        if not _is_media_answer(answer):
            # ANY NON-EMPTY STRING USED TO SATISFY THIS. A single full stop
            # closed the question, which made the gate a formality rather than
            # a decision.
            pending.append(
                f"media for {path} is neither a confirmed asset nor {ACCEPTED_WITHOUT_VIDEO!r}: {answer!r}"
            )
    # A confirmation for a path nobody asked about was silently ignored, so a
    # doctor answering the wrong question looked like a doctor answering.
    unasked = sorted(set(confirmations) - asked)
    if unasked:
        pending.append(f"media confirmations for paths nobody asked about: {unasked}")
    return pending


# The two things a doctor may answer a media question with.
ACCEPTED_WITHOUT_VIDEO = "accepted-without-video"
CONFIRMED_ASSET_PREFIX = "confirmed-asset:"


def confirmed_asset_answer(asset_id: str) -> str:
    """The answer naming the asset this plan's doctor confirmed (D-21)."""
    return CONFIRMED_ASSET_PREFIX + str(asset_id)

# The value the plan writer stamps as `__meta.safety.pipeline` on every result
# the three-layer pipeline produced, and the only thing in a job result that
# names the pipeline that wrote it. Nothing else writes it, so it tells a
# three-layer artifact from an incumbent one without guessing from shape.
CANDIDATE_PIPELINE = "three-layer"


def is_candidate_result(result_json: Any) -> bool:
    """True when this job result came from the three-layer pipeline."""
    meta = result_json.get("__meta") if isinstance(result_json, dict) else None
    safety = meta.get("safety") if isinstance(meta, dict) else None
    return isinstance(safety, dict) and str(safety.get("pipeline") or "") == CANDIDATE_PIPELINE


_CONFIRMED_ASSET = re.compile(r"^confirmed-asset:[A-Za-z0-9._:-]{1,128}$")


def _is_media_answer(answer: str) -> bool:
    """A decision about this artifact: the acceptance, or a confirmed asset.

    HX CC, D-21: any http(s) string used to answer, so an address nobody
    previewed or confirmed could close the question. A URL names no confirmed
    asset; `confirmed-asset:<id>` names the one this plan's doctor confirmed
    (plan_writer.media_confirmations_from_plan reads it from
    __meta.confirmed_media, matched by URL and exercise fingerprint).
    """
    return answer == ACCEPTED_WITHOUT_VIDEO or bool(_CONFIRMED_ASSET.match(answer))


def approve(
    artifact: Mapping[str, Any],
    *,
    doctor_id: int,
    approved_at: str,
    media_confirmations: Mapping[str, str] | None = None,
) -> tuple[dict[str, Any], DoctorApproval]:
    """Record a doctor's yes against the artifact in front of them.

    Returns the artifact marked APPROVED and the approval bound to its
    signature. It does NOT decide whether approval was appropriate — that is the
    doctor's judgement and this only records which artifact it was about.
    """
    approved = dict(artifact)
    approved["approval_state"] = "APPROVED"
    approved["approved_by"] = doctor_id
    approved["approved_at"] = approved_at
    return approved, DoctorApproval(
        doctor_id=doctor_id,
        artifact_signature=str(artifact.get("artifact_signature") or ""),
        approved_at=approved_at,
        media_confirmations=dict(media_confirmations or {}),
    )


def apply_doctor_edit(
    artifact: Mapping[str, Any],
    *,
    doctor_id: int,
    at: str,
    edits: Sequence[Mapping[str, Any]],
    resign: Any,
) -> dict[str, Any]:
    """Record what a doctor changed, and re-sign what they changed it to.

    A doctor editing the draft is the point of the review, not an exception to
    it: they hold the clinical authority the model does not. Two things follow.

    The edit is ATTRIBUTED. Content a doctor wrote is not model output and must
    not be read later as though a verifier had passed it — the edit log names
    who, when, the path, and what it replaced.

    The artifact is RE-SIGNED. An edit produces a different artifact, so any
    approval given before it is an approval of something else and stops
    applying. That is the whole reason approval binds to a signature.

    `resign` is passed in rather than imported so this module keeps no
    dependency on the pipeline that produced the artifact.
    """
    edited = json.loads(json.dumps(dict(artifact)))
    log = list(edited.get("doctor_edits") or [])
    for edit in edits:
        path = str(edit.get("path") or "")
        if not path:
            raise ValueError("a doctor edit must name the path it changes")
        head = path.split(".", 1)[0]
        if head in SERVER_OWNED_PREFIXES:
            raise ValueError(
                f"{path!r} is the server's record, not plan content a doctor edits; "
                "media is answered through the confirmation, not rewritten"
            )
        before = _read_path(edited, path)
        _write_path(edited, path, edit.get("value"))
        log.append(
            {
                "path": path,
                "was": before,
                "now": edit.get("value"),
                "doctor_id": doctor_id,
                "at": at,
                "note": str(edit.get("note") or ""),
            }
        )
    edited["doctor_edits"] = log
    # An edit undoes any approval that came before it.
    edited["approval_state"] = "AWAITING_DOCTOR_REVIEW"
    edited.pop("approved_by", None)
    edited.pop("approved_at", None)
    # Re-signed over the WHOLE artifact, edit log included, so the doctor who
    # approves next is approving the edits too.
    edited["artifact_signature"] = ""
    edited["artifact_signature"] = resign(edited)
    return edited


def _read_path(node: Any, path: str) -> Any:
    for segment in path.split("."):
        if isinstance(node, list):
            index = int(segment)
            node = node[index] if 0 <= index < len(node) else None
        elif isinstance(node, dict):
            node = node.get(segment)
        else:
            return None
    return node


def _write_path(node: Any, path: str, value: Any) -> None:
    segments = path.split(".")
    for segment in segments[:-1]:
        if isinstance(node, list):
            node = node[int(segment)]
        else:
            node = node[segment]
    last = segments[-1]
    if isinstance(node, list):
        node[int(last)] = value
    else:
        node[last] = value


def deliverable_exercises(
    artifact: Mapping[str, Any], approval: "DoctorApproval | None" = None
) -> list[dict[str, Any]]:
    """Every exercise in the plan with the media the patient will actually see.

    Flattened for the delivery surface so the patient view does not have to
    re-derive the binding, and so a missing video is visibly a decision rather
    than an empty field.

    THE DOCTOR'S OWN VIDEO IS PART OF THE ANSWER. This read only the binding, so
    a doctor who supplied a URL through the confirmation still delivered
    `video=None` and a state saying nobody had supplied one. The confirmation is
    consulted here, and a doctor-supplied video is marked as such rather than
    being passed off as the registry's canonical one.
    """
    confirmations = dict(approval.media_confirmations) if approval else {}
    by_path = {
        str(binding.get("claim_path")): binding
        for binding in artifact.get("media_bindings") or []
        if isinstance(binding, dict)
    }
    out: list[dict[str, Any]] = []
    plan = artifact.get("plan") or {}
    for phase_index, phase in enumerate(plan.get("phases") or []):
        if not isinstance(phase, dict):
            continue
        for exercise_index, exercise in enumerate(phase.get("exercises") or []):
            if not isinstance(exercise, dict):
                continue
            path = f"phases.{phase_index}.exercises.{exercise_index}"
            binding = by_path.get(path) or {}
            state = str(binding.get("media_state") or exercise.get("media_state") or "")
            video = exercise.get("video_url") or exercise.get("video")
            reason = binding.get("reason")
            answer = str(confirmations.get(path) or "").strip()
            if state in MEDIA_STATES_NEEDING_CONFIRMATION and answer:
                if answer == ACCEPTED_WITHOUT_VIDEO:
                    state, reason = "NOT_REQUIRED", "the doctor accepted this without a video"
                elif _is_media_answer(answer):
                    # The confirmed asset's video is the exercise's own
                    # video_url; the answer names the asset, never an address.
                    state, reason = "DOCTOR_SUPPLIED", "confirmed by the reviewing doctor"
            out.append(
                {
                    "claim_path": path,
                    "name": exercise.get("name"),
                    "registry_id": exercise.get("exercise_id") or exercise.get("registry_id"),
                    # The delivered shape carries the dose inline and the media
                    # under `video_url`; both are surfaced by the names the
                    # patient view already reads.
                    "dosage": {
                        key: exercise[key]
                        for key in (
                            "sets",
                            "reps",
                            "duration_minutes",
                            "intensity",
                            "frequency",
                            "rest_seconds",
                            "hold_seconds",
                            "days_per_week",
                        )
                        if exercise.get(key) is not None
                    }
                    or exercise.get("dosage"),
                    "video": video,
                    "media_state": state,
                    "media_reason": reason,
                }
            )
    return out


def unresolved_media_questions(artifact: Mapping[str, Any]) -> Sequence[str]:
    """The media questions that hold a plan back: none (RG-5, decided).

    An open question is shown on the review screen from the binding itself
    (`media_bindings`, `preview_candidate_url`, the localized detail); it is
    answered by a confirmation or an acceptance, or closed without a video at
    approval, and never stops approval or delivery.
    """
    return ()
