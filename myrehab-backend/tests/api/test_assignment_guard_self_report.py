"""The system must state, per deployment, whether its assignment filters are guarded.

WHY
---
Every claim about `doctor_patient` authorization here has rested on STATIC
analysis, and it was wrong twice: a grep reported 82 defective sites when 3
were, and it cleared `/clinic-patients` in the other direction. Static analysis
cannot see a filter composed at runtime, built by a helper, or written as raw
SQL.

`app.core.assignment_guard` observes the SQL actually executed and publishes the
counts on `/health`, so the condition is an asserted fact per deployment instead
of a conclusion from reading code. These tests prove the detector WORKS — a
detector that cannot go red is worse than none, because it manufactures
confidence.
"""

from __future__ import annotations

from app.core import assignment_guard as ag


def setup_function() -> None:
    ag.reset()


# ── it must go RED on the real defect shape ─────────────────────────────────


def test_an_unguarded_live_assignment_query_is_flagged():
    """The exact shape of both defects found on 2026-07-27."""
    ag.observe(
        "SELECT doctor_patient.id FROM doctor_patient "
        "WHERE doctor_patient.doctor_id = %(d)s AND doctor_patient.status = 'active'"
    )
    s = ag.snapshot()
    assert s["unguarded"] == 1
    assert s["ok"] is False
    assert s["samples"], "an unguarded query must be sampled so it can be located"


def test_the_sample_never_contains_bound_parameters():
    """Fingerprints reach /health. Bound values carry patient and clinic ids."""
    ag.observe(
        "SELECT * FROM doctor_patient WHERE doctor_patient.patient_id = 4242 "
        "AND doctor_patient.status = 'active'"
    )
    joined = " ".join(ag.snapshot()["samples"])
    assert "4242" not in joined, f"a bound identifier leaked into /health: {joined}"


# ── it must stay GREEN on correct queries ───────────────────────────────────


def test_a_guarded_query_is_counted_as_guarded():
    ag.observe(
        "SELECT doctor_patient.id FROM doctor_patient "
        "WHERE doctor_patient.status = 'active' "
        "AND doctor_patient.episode_ended_at IS NULL "
        "AND doctor_patient.doctor_id = %(d)s"
    )
    s = ag.snapshot()
    assert (s["guarded"], s["unguarded"], s["ok"]) == (1, 0, True)


def test_a_parameterised_status_is_recognised():
    """SQLAlchemy emits `status = %(status_1)s`, not the literal."""
    ag.observe(
        "SELECT * FROM doctor_patient WHERE doctor_patient.status = %(status_1)s "
        "AND doctor_patient.episode_ended_at IS NULL",
        {"status_1": "active"},
    )
    assert ag.snapshot()["guarded"] == 1


def test_a_historical_query_is_not_flagged():
    """Analytics over ended assignments are legitimate and deliberately
    unfiltered. Flagging them would make the signal noise, and a metric nobody
    trusts is not instrumentation."""
    ag.observe("SELECT count(*) FROM doctor_patient WHERE doctor_patient.clinic_id = 22")
    s = ag.snapshot()
    assert s["observed"] == 0 and s["ok"] is True


def test_status_assignment_in_update_set_is_not_a_live_filter():
    """A state transition must not be mistaken for an authorization read.

    This exact SQL shape produced all sampled production false positives: the
    old detector found ``status`` in SET and then fingerprinted only WHERE id.
    """
    ag.observe(
        "UPDATE doctor_patient SET status = %(status)s "
        "WHERE doctor_patient.id = %(doctor_patient_id)s"
    )
    s = ag.snapshot()
    assert s["observed"] == 0 and s["ok"] is True


def test_an_update_filtered_to_active_assignments_still_requires_the_episode_guard():
    """Restricting inspection to WHERE must not blind the detector to writes
    that genuinely filter the live assignment set."""
    ag.observe(
        "UPDATE doctor_patient SET updated_at = now() WHERE doctor_patient.status = 'active'"
    )
    s = ag.snapshot()
    assert s["unguarded"] == 1 and s["ok"] is False


def test_a_bound_non_active_status_is_not_misclassified():
    ag.observe(
        "SELECT * FROM doctor_patient WHERE doctor_patient.status = %(status_1)s",
        {"status_1": "ended"},
    )
    assert ag.snapshot()["observed"] == 0


def test_uppercase_table_name_is_observed():
    ag.observe("SELECT * FROM DOCTOR_PATIENT WHERE status = 'active'")
    assert ag.snapshot()["unguarded"] == 1


def test_unbounded_assignment_update_is_always_flagged():
    ag.observe("UPDATE doctor_patient SET status = 'ended'")
    assert ag.snapshot()["unguarded"] == 1


def test_cte_prefixed_update_inspects_only_its_where_predicate():
    ag.observe(
        "WITH changed AS (SELECT 1) UPDATE doctor_patient SET status = 'active' "
        "WHERE doctor_patient.id = :id",
        {"id": 1},
    )
    assert ag.snapshot()["observed"] == 0


def test_insert_upsert_status_assignment_is_not_a_live_filter():
    ag.observe(
        "INSERT INTO doctor_patient (status) VALUES ('active') "
        "ON CONFLICT (id) DO UPDATE SET status = 'active'"
    )
    assert ag.snapshot()["observed"] == 0


def test_cte_where_does_not_hide_an_unbounded_outer_update():
    ag.observe("WITH x AS (SELECT 1 WHERE true) UPDATE doctor_patient SET status='ended'")
    assert ag.snapshot()["unguarded"] == 1


def test_positional_status_uses_its_own_parameter_not_an_unrelated_one():
    ag.observe(
        "SELECT * FROM doctor_patient WHERE doctor_id = ? AND status = ?",
        ("active", "ended"),
    )
    assert ag.snapshot()["observed"] == 0

    ag.observe(
        "SELECT * FROM doctor_patient WHERE doctor_id = ? AND status = ?",
        ("doctor-1", "active"),
    )
    assert ag.snapshot()["unguarded"] == 1


def test_set_subquery_where_does_not_hide_an_unbounded_update():
    ag.observe("UPDATE doctor_patient SET doctor_id=(SELECT id FROM users WHERE active=true)")
    assert ag.snapshot()["unguarded"] == 1


def test_set_subquery_status_does_not_poison_a_bounded_update():
    ag.observe(
        "UPDATE doctor_patient SET doctor_id=(SELECT id FROM users "
        "WHERE status='active') WHERE doctor_patient.id=:id",
        {"id": 1},
    )
    assert ag.snapshot()["observed"] == 0


def test_quoted_assignment_table_write_is_observed():
    ag.observe("UPDATE \"doctor_patient\" SET status='ended'")
    assert ag.snapshot()["unguarded"] == 1


def test_unbounded_write_inside_cte_is_observed():
    ag.observe(
        "WITH changed AS (UPDATE doctor_patient SET status='ended' RETURNING *) "
        "SELECT * FROM changed WHERE id=1"
    )
    assert ag.snapshot()["unguarded"] == 1


def test_where_text_inside_comment_is_not_a_write_predicate():
    ag.observe("UPDATE doctor_patient SET status='ended' /* WHERE fake */")
    assert ag.snapshot()["unguarded"] == 1


def test_comment_cannot_spoof_the_episode_guard():
    ag.observe("SELECT * FROM doctor_patient WHERE status='active' /* episode_ended_at IS NULL */")
    assert ag.snapshot()["unguarded"] == 1


def test_sql_example_inside_string_is_not_observed_as_a_write():
    ag.observe("SELECT 'UPDATE doctor_patient SET status=''ended''' AS example")
    assert ag.snapshot()["observed"] == 0


def test_status_text_inside_comment_does_not_poison_a_bounded_update():
    ag.observe("UPDATE doctor_patient SET updated_at=now() WHERE id=1 /* status='active' */")
    assert ag.snapshot()["observed"] == 0


def test_nested_block_comment_cannot_spoof_episode_guard():
    ag.observe(
        "SELECT * FROM doctor_patient WHERE status='active' "
        "/* outer /* inner */ episode_ended_at IS NULL */"
    )
    assert ag.snapshot()["unguarded"] == 1


def test_literal_question_mark_does_not_shift_positional_status_bind():
    ag.observe(
        "SELECT * FROM doctor_patient WHERE note='?' AND status=?",
        ("active",),
    )
    assert ag.snapshot()["unguarded"] == 1


def test_escape_string_question_mark_does_not_shift_positional_status_bind():
    ag.observe(
        r"SELECT * FROM doctor_patient WHERE note=E'it\'s ?' AND status=%s",
        ("active",),
    )
    assert ag.snapshot()["unguarded"] == 1


def test_unrelated_tables_are_ignored():
    ag.observe("SELECT * FROM patients WHERE patients.status = 'active'")
    assert ag.snapshot()["observed"] == 0


# ── it must be wired, and never able to break a request ─────────────────────


def test_the_observer_is_installed_on_the_engine():
    """An observer that is never attached reports a permanent, false all-clear —
    the 'fix that exists but is not wired' shape this session found twice."""
    import inspect

    from app.db import database

    src = inspect.getsource(database)
    assert "_install_assignment_guard(engine)" in src, (
        "the guard must be installed on the real engine, or /health reports zeros forever"
    )


def test_health_publishes_the_condition_unconditionally():
    import inspect

    from app import main

    src = inspect.getsource(main)
    assert '"assignment_guard"' in src, "/health must publish the condition"


def test_observation_cannot_raise_on_any_input():
    for bad in (None, 123, b"bytes", "", "doctor_patient", "  status = 'active' "):
        try:
            ag.observe(bad)  # type: ignore[arg-type]
        except TypeError:
            pass  # a non-str is the caller's error, not a request-breaking one
        except Exception as e:  # pragma: no cover
            raise AssertionError(f"observe() raised on {bad!r}: {e}") from e


def test_the_snapshot_reports_zeros_rather_than_disappearing():
    """A key that vanishes when there is nothing to report is not
    instrumentation — that is exactly how 120 empty evidence retrievals went
    unnoticed in this codebase."""
    s = ag.snapshot()
    assert set(s) == {"observed", "guarded", "unguarded", "ok", "samples"}
    assert s["observed"] == 0 and s["ok"] is True
