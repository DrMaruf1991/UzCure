"""Patient-visibility safety invariant (audit fix C-7).

UzCure's core patient-safety guarantee is "no AI plan reaches a patient without
doctor approval." Patient-facing endpoints enforce this two different ways —
some filter `is_approved == True`, others filter `status IN
PATIENT_VISIBLE_STATUSES`. Those agree ONLY IF the transition graph makes the
doctor `APPROVED` gate a CUT-VERTEX: every patient-visible state must be
unreachable from the AI's `DRAFT` entry point once `APPROVED` is removed.

This test proves that graph property. If someone ever adds a shortcut edge
(e.g. VALIDATED -> DELIVERED) that lets a plan become patient-visible without
doctor approval, this fails — catching the drift class before it ships.
"""

from __future__ import annotations

from app.domain.plan.lifecycle import (
    PATIENT_VISIBLE_STATUSES,
    TRANSITIONS,
    PlanStatus,
    is_patient_visible,
)


def _reachable_from(start: PlanStatus, *, removed: set[PlanStatus]) -> set[PlanStatus]:
    """BFS over TRANSITIONS from `start`, never entering a `removed` node."""
    seen: set[PlanStatus] = set()
    frontier = [start]
    while frontier:
        node = frontier.pop()
        for nxt in TRANSITIONS.get(node, frozenset()):
            if nxt in removed or nxt in seen:
                continue
            seen.add(nxt)
            frontier.append(nxt)
    return seen


def test_approved_is_a_cut_vertex_before_patient_visibility():
    """With APPROVED removed, NO patient-visible state is reachable from DRAFT."""
    reachable = _reachable_from(PlanStatus.DRAFT, removed={PlanStatus.APPROVED})
    leaked = reachable & PATIENT_VISIBLE_STATUSES
    assert leaked == set(), (
        f"Patient-visible state(s) {leaked} reachable from DRAFT without passing "
        f"through APPROVED — the doctor-approval invariant is broken."
    )


def test_every_patient_visible_state_is_reachable_only_via_approved():
    """Sanity: with APPROVED present, the visible states ARE reachable (so the
    cut-vertex result above isn't vacuously true because they're unreachable)."""
    reachable = _reachable_from(PlanStatus.DRAFT, removed=set())
    assert PATIENT_VISIBLE_STATUSES <= (reachable | {PlanStatus.DRAFT})


def test_approved_itself_is_not_patient_visible():
    """A plan that is approved but not yet delivered must NOT be patient-visible
    (delivery is a separate, post-approval system step)."""
    assert PlanStatus.APPROVED not in PATIENT_VISIBLE_STATUSES
    assert is_patient_visible(PlanStatus.APPROVED) is False


def test_pending_states_are_not_patient_visible():
    for s in (PlanStatus.DRAFT, PlanStatus.VALIDATED, PlanStatus.REJECTED, PlanStatus.BLOCKED):
        assert is_patient_visible(s) is False


def test_is_patient_visible_accepts_raw_strings_and_fails_closed():
    assert is_patient_visible("delivered") is True
    assert is_patient_visible("draft") is False
    assert is_patient_visible("garbage-status") is False
    assert is_patient_visible(None) is False
