"""Rehabilitation session state machine — Milestone 5, PR 2.

The lifecycle is the whole point of this table: without it a paused session had
nothing to resume from, and the alternative (a timer in localStorage) loses a
patient's work silently when the tab dies.

These tests exercise the model directly. The transition map and the timing maths
are pure functions of state, so they are assertable without a database — and the
cases that matter most (an illegal transition, time accounting across three
pauses) are exactly the ones a DB-backed test would obscure behind fixtures.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.models.rehab_session import (
    ALLOWED_TRANSITIONS,
    SESSION_ACTIVE,
    SESSION_COMPLETED,
    SESSION_PAUSED,
    SESSION_STATES,
    SESSION_STOPPED,
    TERMINAL_STATES,
    RehabSession,
)

T0 = datetime(2026, 7, 22, 10, 0, 0, tzinfo=timezone.utc)


def session(state=SESSION_ACTIVE, started=T0, paused_at=None, paused_seconds=0, ended_at=None):
    s = RehabSession()
    s.state = state
    s.started_at = started
    s.paused_at = paused_at
    s.paused_seconds = paused_seconds
    s.ended_at = ended_at
    return s


# ── the transition map ──────────────────────────────────────────────────────


def test_every_state_has_a_transition_entry():
    """A state missing from the map silently becomes a dead end — nothing can
    leave it, and the API would 409 forever with no explanation."""
    for st in SESSION_STATES:
        assert st in ALLOWED_TRANSITIONS, f"{st} has no transition entry"


def test_active_can_pause_complete_or_stop():
    assert ALLOWED_TRANSITIONS[SESSION_ACTIVE] == {
        SESSION_PAUSED,
        SESSION_COMPLETED,
        SESSION_STOPPED,
    }


def test_paused_can_resume_complete_or_stop():
    # Completing or stopping straight from paused matters: a patient who pauses
    # because something hurt should not have to resume in order to stop.
    assert ALLOWED_TRANSITIONS[SESSION_PAUSED] == {
        SESSION_ACTIVE,
        SESSION_COMPLETED,
        SESSION_STOPPED,
    }


@pytest.mark.parametrize("terminal", [SESSION_COMPLETED, SESSION_STOPPED])
def test_terminal_states_are_dead_ends(terminal):
    """A finished session must not be reopened. Re-entering it would let work be
    appended to a record a clinician has already read."""
    assert ALLOWED_TRANSITIONS[terminal] == frozenset()
    assert session(terminal).is_terminal is True
    for target in SESSION_STATES:
        if target != terminal:
            assert session(terminal).can_transition_to(target) is False


def test_stopped_and_completed_are_distinct():
    """Collapsing them would erase the difference between 'the patient gave up,
    possibly because it hurt' and 'the work finished'."""
    assert SESSION_STOPPED != SESSION_COMPLETED
    assert TERMINAL_STATES == {SESSION_COMPLETED, SESSION_STOPPED}


@pytest.mark.parametrize(
    "frm,to,ok",
    [
        (SESSION_ACTIVE, SESSION_PAUSED, True),
        (SESSION_PAUSED, SESSION_ACTIVE, True),
        (SESSION_ACTIVE, SESSION_COMPLETED, True),
        (SESSION_PAUSED, SESSION_STOPPED, True),
        (SESSION_COMPLETED, SESSION_ACTIVE, False),
        (SESSION_STOPPED, SESSION_ACTIVE, False),
        (SESSION_COMPLETED, SESSION_STOPPED, False),
    ],
)
def test_can_transition_to(frm, to, ok):
    assert session(frm).can_transition_to(to) is ok


# ── time accounting ─────────────────────────────────────────────────────────


def test_active_seconds_is_wall_clock_when_never_paused():
    s = session(started=T0)
    assert s.active_seconds(now=T0 + timedelta(minutes=10)) == 600


def test_active_seconds_subtracts_completed_pauses():
    # 40 minutes wall clock, 25 paused -> 15 minutes of actual exercise.
    # Adherence read off wall clock would be wrong by more than double.
    s = session(started=T0, paused_seconds=25 * 60)
    assert s.active_seconds(now=T0 + timedelta(minutes=40)) == 15 * 60


def test_active_seconds_counts_the_IN_FLIGHT_pause():
    """A session paused an hour ago must not keep accruing active time while
    nobody is exercising."""
    s = session(state=SESSION_PAUSED, started=T0, paused_at=T0 + timedelta(minutes=5))
    # 65 minutes elapsed, 60 of them paused.
    assert s.active_seconds(now=T0 + timedelta(minutes=65)) == 5 * 60


def test_pauses_accumulate_rather_than_overwrite():
    """Three pauses must add up. Overwriting would report only the last one and
    overstate exercise time."""
    s = session(started=T0, paused_seconds=60 + 120 + 30)
    assert s.active_seconds(now=T0 + timedelta(minutes=20)) == 1200 - 210


def test_active_seconds_freezes_after_the_session_ends():
    s = session(
        state=SESSION_COMPLETED, started=T0, ended_at=T0 + timedelta(minutes=12), paused_seconds=120
    )
    # Long after the fact, the answer must not drift.
    assert s.active_seconds(now=T0 + timedelta(days=3)) == 12 * 60 - 120


def test_active_seconds_never_goes_negative():
    """Clock skew or a bad paused_seconds must not produce a negative duration
    that downstream adherence maths would treat as valid."""
    s = session(started=T0, paused_seconds=99999)
    assert s.active_seconds(now=T0 + timedelta(minutes=1)) == 0


def test_naive_timestamps_do_not_raise():
    """Rows written before the tz-aware default, or read back from a naive
    column, must not blow up the subtraction on a patient's screen."""
    s = session(started=datetime(2026, 7, 22, 10, 0, 0))  # no tzinfo
    assert s.active_seconds(now=T0 + timedelta(minutes=5)) == 300


def test_active_seconds_is_zero_without_a_start():
    s = session(started=None)
    assert s.active_seconds(now=T0) == 0
