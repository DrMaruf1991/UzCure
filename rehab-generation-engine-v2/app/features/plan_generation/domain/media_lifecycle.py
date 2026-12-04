"""The ONE media lifecycle of a plan exercise (owner media rules, 2026-10-11).

INTERNAL VIDEO FIRST -> DOCTOR-PROVIDED URL IF MISSING -> VALIDATE -> PREVIEW
-> CONFIRM -> APPROVED PATIENT DELIVERY.

Every surface that tells the doctor (or the patient) what video an exercise
has reads this vocabulary; the older four-word `state` of the review contract
(bound / awaiting_confirmation / unavailable / not_required) is a projection
of it (`legacy_state`) kept only so an un-updated client keeps rendering.

    library_bound                           an approved internal library video is bound to
                                            this exercise at generation; it is released to
                                            the patient by the doctor's plan approval, with
                                            no per-exercise confirmation (owner rule 1)
    not_required                            the registry states the movement needs no
                                            demonstration (a complete state, never a gap)
    none                                    no internal video: "No internal video available
                                            -> + Add Video". Never blocks generation or the
                                            exercise (owner rule 2)
    doctor_url_pending_validation           the doctor submitted a URL; source, playability,
                                            embedding and licence checks have not finished
    doctor_url_quarantined                  the URL failed a check (`quarantine_reason`); it is
                                            never delivered and the exercise stays (rule 7)
    doctor_url_previewable                  every automatic check passed; the large preview is
                                            available; the doctor has not confirmed it
    doctor_url_confirmed_awaiting_approval  the doctor confirmed it for this exercise and plan
                                            version; it reaches the patient only with the plan
                                            approval, or a recorded media-specific approval
                                            when added after the plan was approved (rule 6)
    delivered                               the patient receives it (approved plan)

This module is a functional contract (identities and states), not clinical
content.
"""

from __future__ import annotations

from typing import Literal

LIBRARY_BOUND = "library_bound"
NOT_REQUIRED = "not_required"
NONE = "none"
DOCTOR_URL_PENDING_VALIDATION = "doctor_url_pending_validation"
DOCTOR_URL_QUARANTINED = "doctor_url_quarantined"
DOCTOR_URL_PREVIEWABLE = "doctor_url_previewable"
DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL = "doctor_url_confirmed_awaiting_approval"
DELIVERED = "delivered"

MEDIA_LIFECYCLE: tuple[str, ...] = (
    LIBRARY_BOUND,
    NOT_REQUIRED,
    NONE,
    DOCTOR_URL_PENDING_VALIDATION,
    DOCTOR_URL_QUARANTINED,
    DOCTOR_URL_PREVIEWABLE,
    DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL,
    DELIVERED,
)
MediaLifecycle = Literal[
    "library_bound",
    "not_required",
    "none",
    "doctor_url_pending_validation",
    "doctor_url_quarantined",
    "doctor_url_previewable",
    "doctor_url_confirmed_awaiting_approval",
    "delivered",
]

#: Why a doctor-provided URL is quarantined. Each names the check that failed.
QUARANTINE_REASONS: tuple[str, ...] = (
    "source_not_permitted",        # scheme/host/address refused (https only, no private address)
    "not_playable",                # bytes are not a playable mp4/webm container, or unreachable
    "embedding_not_permitted",     # the source states it may not be embedded/served
    "licence_not_attested",        # no applicable licence was recorded for the use
    "too_large",                   # exceeds the managed media size bound
    "content_changed",             # the source changed after validation
)
QuarantineReason = Literal[
    "source_not_permitted",
    "not_playable",
    "embedding_not_permitted",
    "licence_not_attested",
    "too_large",
    "content_changed",
]

#: States in which a patient may receive the video once the plan is approved.
RELEASABLE_ON_APPROVAL = frozenset({LIBRARY_BOUND, DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL})

_LEGACY = {
    LIBRARY_BOUND: "bound",
    DELIVERED: "bound",
    NOT_REQUIRED: "not_required",
    DOCTOR_URL_PREVIEWABLE: "awaiting_confirmation",
    DOCTOR_URL_CONFIRMED_AWAITING_APPROVAL: "bound",
}


def legacy_state(status: str) -> str:
    """The review contract's older four-word state for a lifecycle status."""
    return _LEGACY.get(status, "unavailable")
