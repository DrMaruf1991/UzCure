"""Per exercise: its media state and the semantics of every dose field.

MEDIA. The plan's own `media_state` label speaks two vocabularies (the delivered
available / not_required / unavailable / awaiting_confirmation, and legacy rows
with none), and a label can disagree with the authority projection, which strips
a video nobody confirmed (media_binding.project_media_authority). The screen
therefore read "available" next to an empty video. Here the state is one of
four, decided from the projected exercise:

    bound                  a video the patient will receive (`video_url` survived
                           the authority projection: confirmed or reviewed)
    awaiting_confirmation  the registry offers a video awaiting the doctor's
                           preview and confirmation for this plan (RG-6)
    not_required           the registry says the movement needs no demonstration
    unavailable            no video, none awaiting confirmation

`label` keeps the exercise's own stored value, so nothing is lost.

`delivery_reason` (staging 2026-10-10, jobs 8b29f360/bdd24020/092c21f0/100cedf4):
an exercise whose registry row holds a REVIEWED video that native admission
refused (NATIVE_MEDIA_REASON_CODES, e.g. NATIVE_MEDIA_STORAGE_UNAVAILABLE) is
"unavailable" for the patient, but it is not "no video". Served without a
reason, the doctor read "no internal video" next to an owner-approved
demonstration. The exact refusal code now travels with the state; it is null
whenever the state already says everything (bound, awaiting, not required, or
truly no reviewed video).

DOSE (review contract plan-review/1.1.0). Every field is
`{value, state, unit}` (+ `reason` for a blank): `value` is the exercise's own
value when stated and null otherwise; `state` is
`dose_applicability.applicability_for_exercise` (stated / missing /
not_applicable / not_stated_ok); `unit` is `DOSE_FIELD_UNITS`. A field the
projection does not list (a pain limit the exercise does not state, owner
decision 2026-10-01) is absent here too. A job stored before this contract
projects the same way: the read computes it from the stored exercise.
"""

from __future__ import annotations

from typing import Any

BOUND = "bound"
AWAITING_CONFIRMATION = "awaiting_confirmation"
NOT_REQUIRED = "not_required"
UNAVAILABLE = "unavailable"
MEDIA_STATES: tuple[str, ...] = (BOUND, AWAITING_CONFIRMATION, UNAVAILABLE, NOT_REQUIRED)


def delivery_reason(state: str, binding: dict) -> str | None:
    """Why a reviewed registry video is not delivered, or None."""
    from app.features.plan_generation.application.pipeline.registry_binding import NATIVE_MEDIA_REASON_CODES

    code = str(binding.get("reason_code") or "")
    if state != UNAVAILABLE or binding.get("accepted_without_video") is True:
        return None
    return code if code in NATIVE_MEDIA_REASON_CODES else None


def media_state(view: dict, path: str, exercise: dict) -> str:
    from app.features.plan_generation.application.media_binding import (
        awaiting_registry_confirmation,
    )

    if str(exercise.get("video_url") or "").strip():
        return BOUND
    label = str(exercise.get("media_state") or "")
    if label == AWAITING_CONFIRMATION or awaiting_registry_confirmation(view, path):
        return AWAITING_CONFIRMATION
    if label == NOT_REQUIRED:
        return NOT_REQUIRED
    return UNAVAILABLE


def media_status(view: dict, path: str, exercise: dict, binding: dict, *, approved: bool) -> str:
    """The exercise's media LIFECYCLE status (domain/media_lifecycle), one source of truth.

    `state` above is its legacy four-word projection for un-updated clients.
    """
    from app.features.plan_generation.application.media_binding import library_binding
    from app.features.plan_generation.domain import media_lifecycle as lc

    if str(binding.get("lifecycle") or "") in lc.MEDIA_LIFECYCLE and str(binding.get("lifecycle")) not in (
        lc.LIBRARY_BOUND,
    ):
        # A doctor-URL state recorded on the binding (Add Video flow) is authoritative.
        status = str(binding["lifecycle"])
        return lc.DELIVERED if approved and status in lc.RELEASABLE_ON_APPROVAL else status
    if str(exercise.get("video_url") or "").strip():
        if library_binding(view, path) is not None:
            return lc.DELIVERED if approved else lc.LIBRARY_BOUND
        return lc.DELIVERED if approved else lc.DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL
    state = media_state(view, path, exercise)
    if state == NOT_REQUIRED:
        return lc.NOT_REQUIRED
    if state == AWAITING_CONFIRMATION:
        return lc.DOCTOR_URL_PREVIEWABLE
    return lc.NONE


def exercise_semantics(view: Any, *, approved: bool = False) -> list[dict[str, Any]]:
    """One row per exercise of the doctor's view, in plan order.

    `approved`: the job's plan is approved, so a releasable video is delivered."""
    from app.features.plan_generation.domain.dose_applicability import (
        DOSE_FIELD_UNITS,
        applicability_for_exercise,
    )

    if not isinstance(view, dict):
        return []
    bindings = {
        str(b.get("claim_path") or ""): b
        for b in ((view.get("__meta") or {}).get("safety") or {}).get("media_bindings") or []
        if isinstance(b, dict)
    }
    rows: list[dict[str, Any]] = []
    for pi, phase in enumerate(view.get("phases") or []):
        if not isinstance(phase, dict):
            continue
        for ei, exercise in enumerate(phase.get("exercises") or []):
            if not isinstance(exercise, dict):
                continue
            path = f"phases.{pi}.exercises.{ei}"
            binding = bindings.get(path, {})
            dose = {
                field: {
                    "value": exercise.get(field) if state["state"] == "stated" else None,
                    "state": state["state"],
                    "unit": DOSE_FIELD_UNITS[field],
                    "reason": state.get("reason"),
                }
                for field, state in applicability_for_exercise(exercise).items()
            }
            state = media_state(view, path, exercise)
            status = media_status(view, path, exercise, binding, approved=approved)
            from app.features.plan_generation.domain.media_lifecycle import legacy_state

            rows.append(
                {
                    "path": path,
                    "registry_id": binding.get("registry_id") or None,
                    "media": {
                        # ROOT V1: the lifecycle the doctor and the patient read;
                        # `state` is its legacy projection (one source of truth).
                        "status": status,
                        "quarantine_reason": binding.get("quarantine_reason") or None,
                        "state": legacy_state(status),
                        "delivery_reason": delivery_reason(state, binding),
                        "label": str(exercise.get("media_state") or "") or None,
                        "candidate_url": str(binding.get("preview_candidate_url") or "").strip() or None,
                        "accepted_without_video": binding.get("accepted_without_video") is True,
                    },
                    "dose": dose,
                }
            )
    return rows
