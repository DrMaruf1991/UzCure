"""A plan the patient can SEE must be a plan the patient can DO.

Three call sites each invented their own answer to "may the patient perform this
plan today", and all three disagreed:

    plan_slicer.py:607   status IN (active, paused, delivered)  -> RENDERS today
    task_service.py:77   status == "active"                     -> ALLOWS start/complete
    task_scheduler:284   status IN (approved, active)           -> GENERATES tasks

The v2 generation pipeline ends at DELIVERED and never transitions to ACTIVE
(`plan_writer` sets `status = 'delivered'`; the only DELIVERED->ACTIVE path left
is the legacy approval route). The consequences are exactly what the
disagreement predicts, and all three were reproduced:

  * the patient's Today screen LISTED the exercises and returned 409 on every
    Start and Done -- visible but not executable, which is the worst state
    available: the patient believes the app is broken and the doctor sees
    perfect non-adherence;
  * both ongoing generators excluded `delivered`, so daily tasks stopped for
    good once the days materialised at delivery ran out (max 28);
  * `approved` was accepted for generation, so a plan the doctor had approved
    but NOT delivered seeded the patient's task feed before the patient was ever
    meant to see it.

The fix is one named concept in the domain, not a fourth predicate at a fourth
call site.
"""

from __future__ import annotations

import inspect

import pytest

from app.domain.plan.lifecycle import (
    ACTIVE_STATUSES,
    EXECUTABLE_STATUSES,
    PATIENT_VISIBLE_STATUSES,
    is_executable,
)


@pytest.mark.parametrize("status", ["delivered", "active"])
def test_a_live_plan_is_executable(status):
    assert is_executable(status) is True


@pytest.mark.parametrize("status", ["approved", "paused", "completed", "draft", "rejected", "blocked"])
def test_everything_else_is_not(status):
    assert is_executable(status) is False


def test_delivered_is_the_status_the_pipeline_actually_ends_at():
    """If the v2 writer ever stops ending at delivered, revisit this."""
    src = inspect.getsource(
        __import__(
            "app.features.plan_generation.infrastructure.plan_writer",
            fromlist=["x"],
        )
    )
    assert "SET status = 'delivered'" in src


def test_it_is_a_distinct_concept_from_the_two_that_already_existed():
    """ACTIVE_STATUSES includes APPROVED (not yet the patient's) and PAUSED
    (deliberately suspended). PATIENT_VISIBLE_STATUSES includes PAUSED and
    COMPLETED -- visible, but not performable. Neither is this question."""
    assert EXECUTABLE_STATUSES != ACTIVE_STATUSES
    assert EXECUTABLE_STATUSES != PATIENT_VISIBLE_STATUSES
    assert EXECUTABLE_STATUSES < PATIENT_VISIBLE_STATUSES


def test_the_execution_gate_uses_it():
    from app.services import task_service

    src = inspect.getsource(task_service)
    assert "is_executable(plan.status)" in src
    assert 'plan.status != "active"' not in src


def test_the_execution_gate_still_blocks_a_paused_plan():
    """Pause is orthogonal to status and must remain a separate check."""
    from app.services import task_service

    src = inspect.getsource(task_service)
    assert "bool(plan.is_paused)" in src


def test_ongoing_generation_uses_the_same_definition():
    from app.services import task_scheduler

    src = inspect.getsource(task_scheduler)
    assert "_EXECUTABLE_STATUS_VALUES" in src
    assert '["approved", "active"]' not in src, (
        "generating for an APPROVED plan seeds the patient's feed before "
        "delivery; excluding DELIVERED stops the feed entirely"
    )


def test_the_renderer_and_the_gate_no_longer_disagree():
    """Anything the patient can be shown as today's work must be executable,
    unless it is paused or finished."""
    from app.services import plan_slicer

    src = inspect.getsource(plan_slicer)
    assert '"active", "paused", "delivered"' in src
    rendered_and_live = {"active", "delivered"}
    assert all(is_executable(s) for s in rendered_and_live)
