"""E4-1, DD-9/E5: the whole migration chain, from an empty database, as the deploy's migration role.

The deploy runs `alembic upgrade heads` at boot as the schema owner, a role that is
neither superuser nor BYPASSRLS (deploy/hetzner/bootstrap/db-roles.sh). This proves on
PostgreSQL, as that role:

1. `upgrade head` from an empty database succeeds (E4-1: v1146 used to raise);
2. `downgrade base` succeeds and leaves nothing behind but the version table
   (E5: destructive/no-op downgrades; a mid-run COMMIT in 14553b8142df's downgrade
   made the run "succeed" while PostgreSQL rolled back everything after it);
3. `upgrade head` again yields exactly the catalog of step 1 (columns, defaults,
   constraints, indexes, policies, RLS flags, functions, triggers, grants);
4. per revision, the downgrade undoes what that revision's upgrade did on this
   database. The revisions that still do not (recorded below, measured) may only
   shrink: a new revision whose downgrade drops what it did not create, or leaves
   what it created, fails here.
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text

from tests.migrations._deploy_role_database import (
    PG_TEST_URL,
    alembic_as_owner,
    catalog,
    deploy_role_database,
    schema_traces,
)

pytestmark = pytest.mark.skipif(not PG_TEST_URL, reason="requires PostgreSQL (TEST_DATABASE_URL)")

# Revisions whose downgrade is not yet the exact inverse of their upgrade on a database
# built from this chain (measured 2026-10-05 on PostgreSQL 16). Every one of them still
# lets `downgrade base` pass and the chain round-trip to an identical schema; the
# mismatch is at intermediate revisions of the 2025 history below v1000 (objects
# dropped one revision early or late by sibling branches of the merged DAG, and
# legacy "guard" revisions whose upgrade is a no-op here). Every revision from v1000
# on is exact. Recorded, not allowed: the set may only shrink.
RECORDED_UNFAITHFUL_DOWNGRADES = frozenset({
    "14553b8142df",
    "50b760c6da07",
    "8cbdd24047c9",
    "add_fk_indexes",
    "dacfb18d5e25",
    "neuro_registry_001",
    "v050_new_features",
    "v051_video_plan",
    "v060_version_control_safety",
    "v070_complete_features",
    "v092_missing_models",
    "v093_indexes_constraints",
    "v101_missing_tables",
    "v103_zero_hardcoding",
    "v106_multi_tenancy",
    "v610_evidence_architecture",
    "v611_pgvector",
    "v614_plan_gen_fixes",
    "v712_clinic_domain",
    "v800_complete_audit_fixes",
    "v801_doctor_identity_cleanup",
    "v801_missing_tables",
    "v805_semantic_model_alignment",
    "v809_dash_perf_idx",
    "v811_daily_tasks_guard",
    "v813_daily_tasks_full_guard",
    "v815_alerts_schema_guard",
    "v816_patient_meds_guard",
    "v817_plan_ex_guard",
    "v819_evidence_ledger_violations",
    "v827_add_missing_indexes_audit",
    "v830_ref_tables_restore",
    "v831_expand_nutrition_refs",
    "v832_exercise_schema_parity",
    "v930_drop_orphaned_legacy_tables",
    "v947_tenancy_denorm_batch3",
    "v967_medication_dose_slots",
})


def _audit(up_traces, down_traces) -> dict[str, dict[str, set[str]]]:
    deltas, previous = {}, set()
    for revision, state in up_traces:
        deltas[revision] = (state - previous, previous - state)
        previous = state
    findings, previous = {}, up_traces[-1][1]
    for revision, state in down_traces:
        added, removed = state - previous, previous - state
        previous = state
        up_added, up_removed = deltas[revision]
        up_added = {o for o in up_added if not o.startswith("a:alembic_version.")}
        issues = {
            "kept (created by its upgrade)": up_added - removed,
            "dropped (not created by its upgrade)": removed - up_added,
            "not restored (dropped by its upgrade)": up_removed - added,
            "added (not dropped by its upgrade)": added - up_removed,
        }
        issues = {k: v for k, v in issues.items() if v}
        if issues:
            findings[revision] = issues
    return findings


def test_upgrade_downgrade_upgrade_as_the_migration_role():
    with deploy_role_database("o47rt") as db:
        first = alembic_as_owner(db, "upgrade", "head", trace=True)
        up_traces = schema_traces(first.stdout)
        assert up_traces, "the schema trace hook printed nothing"
        catalog_first = catalog(db.superuser_url, db.name)

        down = alembic_as_owner(db, "downgrade", "base", trace=True)
        engine = create_engine(db.superuser_url)
        try:
            with engine.connect() as conn:
                tables = conn.execute(text(
                    "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1"
                )).scalars().all()
                versions = conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
        finally:
            engine.dispose()
        assert tables == ["alembic_version"], f"downgrade base left tables behind: {tables}"
        assert versions == [], f"downgrade base left versions: {versions}"

        findings = _audit(up_traces, schema_traces(down.stdout))
        unrecorded = {r: f for r, f in findings.items() if r not in RECORDED_UNFAITHFUL_DOWNGRADES}
        assert not unrecorded, "downgrade is not the inverse of the upgrade:\n" + "\n".join(
            f"{r}: " + "; ".join(f"{k} {sorted(v)[:6]} ({len(v)})" for k, v in f.items())
            for r, f in sorted(unrecorded.items())
        )
        fixed = RECORDED_UNFAITHFUL_DOWNGRADES - set(findings)
        assert not fixed, f"now faithful; remove from the record: {sorted(fixed)}"

        alembic_as_owner(db, "upgrade", "head")
        catalog_again = catalog(db.superuser_url, db.name)
        assert catalog_again == catalog_first, (
            "the round trip changed the schema:\n  only after: "
            f"{sorted(catalog_again - catalog_first)[:20]}\n  only before: "
            f"{sorted(catalog_first - catalog_again)[:20]}"
        )
