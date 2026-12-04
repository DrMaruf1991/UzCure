"""RehabPlan lifecycle — canonical enums and derived sets.

Single source of truth for `rehab_plans.status`, `safety_verdict`, `risk_level`,
`supervision_level`, `render_mode`. Replaces scattered string literal sets in
`app/api/endpoints/doctor/common.py` and inline checks across endpoints.

Legacy synonyms (`draft_auto`, `awaiting_approval`, `awaiting_start`, `delayed`,
`pending`, `pending_approval`) are coerced via `PlanStatus._missing_` so DB rows
written by older code continue to load. Migration `vNNN_normalize_plan_lifecycle`
backfills these to canonical values; after the migration the coerce path is a
safety net only.
"""

from __future__ import annotations

from enum import Enum


class PlanStatus(str, Enum):
    """Lifecycle workflow state. Canonical 10 values."""

    DRAFT = "draft"
    VALIDATED = "validated"
    APPROVED = "approved"
    DELIVERED = "delivered"
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    EXPIRED = "expired"
    REJECTED = "rejected"
    BLOCKED = "blocked"

    @classmethod
    def _missing_(cls, value):
        if not isinstance(value, str):
            return None
        v = value.strip().lower()
        return _LEGACY_STATUS_MAP.get(v)


_LEGACY_STATUS_MAP: dict[str, "PlanStatus"] = {
    "draft_auto": PlanStatus.DRAFT,
    "pending": PlanStatus.DRAFT,
    "awaiting_approval": PlanStatus.VALIDATED,
    "pending_approval": PlanStatus.VALIDATED,
    "awaiting_start": PlanStatus.DELIVERED,
    "delayed": PlanStatus.ACTIVE,
}


PENDING_STATUSES: frozenset[PlanStatus] = frozenset(
    {
        PlanStatus.DRAFT,
        PlanStatus.VALIDATED,
    }
)

ACTIVE_STATUSES: frozenset[PlanStatus] = frozenset(
    {
        PlanStatus.APPROVED,
        PlanStatus.DELIVERED,
        PlanStatus.ACTIVE,
        PlanStatus.PAUSED,
    }
)

# Statuses in which the patient may actually PERFORM the plan today.
#
# This concept had no name, and three call sites each invented their own answer:
#
#   plan_slicer.py:607   status IN (active, paused, delivered)   -> RENDERS today
#   task_service.py:77   status == "active"                      -> ALLOWS start/complete
#   task_scheduler:284   status IN (approved, active)            -> GENERATES tasks
#
# All three disagree, and the v2 generation pipeline ends at DELIVERED and never
# transitions to ACTIVE (plan_writer sets `status = 'delivered'`; the only
# DELIVERED->ACTIVE path in the codebase is the legacy approval route). The
# consequences were exactly what the disagreement predicts:
#
#   * the patient's Today screen LISTED the exercises and returned 409 on every
#     "Start" and "Done" -- visible but not executable;
#   * both ongoing task generators excluded `delivered`, so daily tasks stopped
#     permanently once the 28 days materialised at delivery ran out;
#   * `approved` was accepted for generation, so a plan the doctor had approved
#     but NOT delivered seeded the patient's task feed.
#
# ACTIVE_STATUSES is not the right set for this: it includes APPROVED (not yet
# the patient's) and PAUSED (deliberately suspended). PATIENT_VISIBLE_STATUSES
# is not either: it includes PAUSED and COMPLETED, which are visible but not
# performable. Hence a third, explicit concept rather than a fourth ad-hoc
# predicate at a fourth call site.
#
# Being paused is a separate, orthogonal flag and is still checked by callers.
EXECUTABLE_STATUSES: frozenset[PlanStatus] = frozenset(
    {
        PlanStatus.DELIVERED,
        PlanStatus.ACTIVE,
    }
)


def is_executable(status) -> bool:
    """True when the patient may perform this plan's tasks today.

    Accepts the enum or its raw string, like the sibling helpers, because
    callers read the value straight off the ORM row.
    """
    raw = getattr(status, "value", status)
    return any(raw == s.value for s in EXECUTABLE_STATUSES)


TERMINAL_STATUSES: frozenset[PlanStatus] = frozenset(
    {
        PlanStatus.COMPLETED,
        PlanStatus.EXPIRED,
        PlanStatus.REJECTED,
        PlanStatus.BLOCKED,
    }
)


# Patient-visible plan states — frontend "my plan" page filters by these.
PATIENT_VISIBLE_STATUSES: frozenset[PlanStatus] = frozenset(
    {
        PlanStatus.DELIVERED,
        PlanStatus.ACTIVE,
        PlanStatus.PAUSED,
        PlanStatus.COMPLETED,
    }
)


def is_patient_visible(status) -> bool:
    """Single source of truth for "may a patient see this plan".

    Endpoints historically split between an ``is_approved`` boolean filter and a
    ``status IN PATIENT_VISIBLE_STATUSES`` filter; those agree ONLY because the
    transition graph makes every patient-visible state reachable exclusively via
    the doctor ``APPROVED`` gate (proven by `test_plan_visibility_invariant`).
    New patient-facing reads MUST route through this helper so the two never
    drift apart. Unknown/garbage status → not visible (fail-closed).
    """
    try:
        return PlanStatus(status) in PATIENT_VISIBLE_STATUSES
    except ValueError:
        return False


# Allowed state transitions. Mirrors `RehabPlan.transition_to.VALID_TRANSITIONS`
# but using canonical enum values only. Dead source states (`pending_approval`,
# `awaiting_start`, `delayed`) removed.
TRANSITIONS: dict[PlanStatus, frozenset[PlanStatus]] = {
    PlanStatus.DRAFT: frozenset({PlanStatus.VALIDATED, PlanStatus.REJECTED, PlanStatus.BLOCKED}),
    PlanStatus.VALIDATED: frozenset({PlanStatus.APPROVED, PlanStatus.REJECTED, PlanStatus.BLOCKED}),
    PlanStatus.APPROVED: frozenset({PlanStatus.DELIVERED, PlanStatus.EXPIRED}),
    PlanStatus.DELIVERED: frozenset({PlanStatus.ACTIVE, PlanStatus.EXPIRED}),
    PlanStatus.ACTIVE: frozenset({PlanStatus.PAUSED, PlanStatus.COMPLETED, PlanStatus.EXPIRED}),
    PlanStatus.PAUSED: frozenset({PlanStatus.ACTIVE, PlanStatus.EXPIRED}),
    PlanStatus.REJECTED: frozenset({PlanStatus.DRAFT}),
    PlanStatus.COMPLETED: frozenset({PlanStatus.EXPIRED}),
    PlanStatus.BLOCKED: frozenset(),
    PlanStatus.EXPIRED: frozenset(),
}


class SafetyVerdict(str, Enum):
    """Post-LLM fortress verdict. `BLOCK` (deprecated in legacy code) is not
    a valid value — fortress writes OK / RESTRICT / HARD_RESTRICT only.
    """

    OK = "OK"
    RESTRICT = "RESTRICT"
    HARD_RESTRICT = "HARD_RESTRICT"

    @classmethod
    def _missing_(cls, value):
        if not isinstance(value, str):
            return None
        v = value.strip().upper()
        if v == "BLOCK":
            return cls.HARD_RESTRICT
        return None


class RiskLevel(str, Enum):
    NO_RISK = "no_risk"
    LOW_RISK = "low_risk"
    MODERATE_RISK = "moderate_risk"
    HIGH_RISK = "high_risk"

    @classmethod
    def _missing_(cls, value):
        # Canonical taxonomy is `<level>_risk`. Legacy/short-form values
        # (`low`, `moderate`, `high`, `none`) appear in older patient rows,
        # workload heuristics, and test seeds; normalize them to the single
        # canonical member so `RiskLevel(x)` accepts either vocabulary.
        # Truly unknown values still return None -> ValueError (e.g. seeded
        # garbage or a typo is never silently coerced).
        if not isinstance(value, str):
            return None
        v = value.strip().lower()
        return {
            "low": cls.LOW_RISK,
            "moderate": cls.MODERATE_RISK,
            "high": cls.HIGH_RISK,
            "none": cls.NO_RISK,
            "no": cls.NO_RISK,
        }.get(v)


class SupervisionLevel(str, Enum):
    SELF = "self"
    REMOTE = "remote"
    IN_PERSON = "in_person"


class RenderMode(str, Enum):
    AI_COMPOSED = "AI_COMPOSED"
    TEMPLATE_RENDERED = "TEMPLATE_RENDERED"
    BLOCKED = "BLOCKED"


# Sets used by doctor dashboard + safety bucket classifier.
HIGH_RISK_LEVELS: frozenset[RiskLevel] = frozenset(
    {
        RiskLevel.MODERATE_RISK,
        RiskLevel.HIGH_RISK,
    }
)


__all__ = [
    "ACTIVE_STATUSES",
    "HIGH_RISK_LEVELS",
    "PATIENT_VISIBLE_STATUSES",
    "PENDING_STATUSES",
    "is_patient_visible",
    "PlanStatus",
    "RenderMode",
    "RiskLevel",
    "SafetyVerdict",
    "SupervisionLevel",
    "TERMINAL_STATUSES",
    "TRANSITIONS",
]
