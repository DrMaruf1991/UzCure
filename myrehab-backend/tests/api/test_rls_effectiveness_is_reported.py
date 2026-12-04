"""/health must state whether DB-level tenant isolation is actually in force.

THE SILENT FAILURE THIS SURFACES
--------------------------------
`database.py` builds the request engine as:

    _app_database_url = os.getenv("APP_DATABASE_URL") or DATABASE_URL

Requests run as `myrehab_app` (rolbypassrls = False), so the 25 RLS policies
across 20 tables genuinely apply — verified live 2026-07-28 on the real request
role: a clinic-22 row returns 1 under app.clinic_id=22 and 0 under 1 or 999.

But clear that ONE app setting and the engine silently falls back to
`DATABASE_URL`, whose role is `myrehabadmin` with BYPASSRLS = True. Every policy
becomes decorative, no error is raised, nothing logs, and the app keeps serving.
Tenant isolation would silently drop to app-layer only.

I nearly reported that as a live defect after testing through the ADMIN
connection — the wrong one. This endpoint means nobody has to guess which
connection they measured.
"""

from __future__ import annotations

import inspect


def test_health_publishes_the_rls_condition():
    from app import main

    src = inspect.getsource(main)
    assert '"rls": _rls_condition()' in src, "/health must report DB-level isolation"


def test_the_condition_names_the_request_role_and_whether_it_bypasses():
    from app import main

    src = inspect.getsource(main._rls_condition)
    for field in ("request_role", "bypasses_rls", "effective"):
        assert field in src, f"{field} must be reported"


def test_coverage_is_reported_with_its_denominator():
    """A count without a denominator is not a condition.

    The first version reported `tables_protected: 25, effective: true` — true,
    and misleading: 46 of 71 tenant-carrying tables had NO policy, so it read as
    an all-clear at 35% coverage. Found by asking the database to enumerate its
    own uncovered surface, not by inspection.
    """
    from app import main

    src = inspect.getsource(main._rls_coverage_summary)
    for field in (
        "tenant_tables",
        "tenant_tables_covered",
        "tenant_tables_uncovered",
        "tenant_tables_documented_exceptions",
        "tenant_tables_unaccounted",
        "documented_exceptions",
        "unaccounted_tables",
        "coverage_pct",
        "fully_covered",
    ):
        assert field in src, f"{field} must be reported"


def test_partial_coverage_cannot_claim_to_be_complete():
    """`effective` and `fully_covered` must be separate: policies over a third
    of the surface are real defence in depth, but they are not completeness."""
    from app import main

    src = inspect.getsource(main._rls_coverage_summary)
    assert "not unaccounted" in src, "fully_covered must fail only on unaccounted tenant tables"


def test_documented_uncovered_tables_do_not_degrade_rls_completeness():
    from app import main

    summary = main._rls_coverage_summary(
        tenant=3,
        covered=1,
        # plan_generation_jobs was the second example until v1132 policied it.
        uncovered={"clinic_domains", "active_plan_mutex"},
    )

    assert summary["tenant_tables_uncovered"] == 2
    assert summary["tenant_tables_documented_exceptions"] == 2
    assert summary["tenant_tables_unaccounted"] == 0
    assert summary["unaccounted_tables"] == []
    assert summary["fully_covered"] is True


def test_unaccounted_uncovered_table_degrades_rls_completeness():
    from app import main

    summary = main._rls_coverage_summary(
        tenant=2,
        covered=1,
        uncovered={"new_clinical_table"},
    )

    assert summary["tenant_tables_unaccounted"] == 1
    assert summary["unaccounted_tables"] == ["new_clinical_table"]
    assert summary["fully_covered"] is False


def test_effective_requires_both_no_bypass_and_actual_policies():
    """Neither alone is enough: a non-bypass role with zero protected tables is
    not isolation, and policies under a BYPASSRLS role are decorative."""
    from app import main

    src = inspect.getsource(main._rls_condition)
    assert "(not bypasses)" in src and "protected" in src


def test_it_uses_the_request_engine_not_the_admin_one():
    """Measuring the admin connection is exactly the mistake this prevents:
    SessionLocal binds to app_engine, which is the one serving requests."""
    from app import main
    from app.db import database

    assert "SessionLocal" in inspect.getsource(main._rls_condition)
    assert "bind=app_engine" in inspect.getsource(database), (
        "SessionLocal must bind the request engine, or the probe measures the wrong connection"
    )


def test_the_probe_cannot_fail_the_health_check():
    from app import main

    src = inspect.getsource(main._rls_condition)
    assert "except Exception" in src and "finally" in src
