"""
Run all seeds (exercises + v6.1 tables).
Usage: python -m app.seeds.run_all
"""

import contextlib
import logging

logger = logging.getLogger(__name__)


def run_exercise_seeder():
    """Seed exercise_library from all 14 registries (~1475 exercises). Idempotent."""
    try:
        from app.db.database import SessionLocal
        from app.services.db_seeder import seed_exercises

        db = SessionLocal()
        try:
            count = seed_exercises(db)
            if count > 0:
                logger.info(f"  [exercises] Seeded {count} NEW exercises into exercise_library")
            else:
                logger.info("  [exercises] Already up to date")
        finally:
            db.close()
    except Exception as e:
        logger.warning(f"  [exercises] Seed failed: {e}")
        raise  # P3-1 FIX: propagate so start.sh can detect failure


def run_v61_seeds():
    """Run the v6.1 clinical seeds whose tables are read by live code.

    Only seeders whose target table is queried on a live request / plan-gen
    path are kept (drug-safety oracle, evidence/appraisal, transparency and
    patient-facing endpoints). Seeders for tables with no live reader were
    removed.

    Excluded by design — produced at runtime by the LLM pipeline, not seeded:
      - news/journal feeds, board questions, CME events, clinical cases
        (see UzCure_NewsDR.md — RULE 1: no hardcoded medical knowledge)
      - patient education cards (generated per-patient from live case history)
    """
    # S9 (P2): no clinical table is seeded by the service. seed_exercise_tags wrote
    # dosage ranges into exercise_library rows from a by-exercise-TYPE table
    # (DOSAGE_BY_TYPE), a dose template laid over the registry; seed_mesh_mappings
    # wrote a hand-written disease-to-MeSH table; seed_form_rules wrote 30 "form
    # rules" (joint-angle limits per exercise with condition codes) read only by the
    # retired pose surface's VisionGuard. All three are deleted.
    _seeds_to_run: list = []
    _failures = []
    for _name, _seed_fn in _seeds_to_run:
        try:
            _seed_fn()
        except Exception as _seed_err:
            logger.error(f"[run_v61_seeds] {_name} raised: {_seed_err}")
            _failures.append((_name, str(_seed_err)[:200]))
    if _failures:
        raise RuntimeError(
            f"{len(_failures)} seed(s) raised: " + ", ".join(f"{n}({e})" for n, e in _failures)
        )


def run_test_user_seed():
    """Run the explicitly gated account seeds used for end-to-end demonstrations.

    Idempotent and self-guarding (never raises), gated by SEED_TEST_USERS
    (default on). See app/seeds/seed_test_users.py for the security note.
    """
    from app.seeds.seed_test_users import seed as seed_test_users
    from app.seeds.seed_test_users import seed_gp_workspace_demo

    seed_test_users()
    seed_gp_workspace_demo()


def run_feature_flag_seed():
    """Seed the feature_flags rows every boot, inserting only what is absent.

    `seed_default_flags` existed with no caller: the table was empty on
    staging, so every flag resolved to disabled, and the audit hash-chain
    worker and its verify job ran as no-ops while the scheduler ledger said
    "executed". Idempotent by construction (it inserts only missing names and
    never touches an existing row), so an operator's explicit disable stays.

    Of the eleven defaults, the only flags with a live reader whose value
    this changes on an empty table are the safety/audit ones seeded ON:
    `audit_hash_chain` (audit_chain.chain_is_enabled) and
    `enforce_clinic_membership` (deps/tenant.get_current_clinic_id).
    `rls_tenant_isolation` has no reader (the RLS policy reads `rls_strict`),
    `offline_mode` / `fhir_endpoints` are seeded OFF, and the rest
    (multi_llm_failover, token_cost_tracking, circuit_breaker,
    enhanced_audit_trail, zero_hallucination_validation, validator_v2) are
    read by nothing.
    """
    from app.db.database import SessionLocal
    from app.services.feature_flags import seed_default_flags

    db = SessionLocal()
    try:
        seed_default_flags(db)
        logger.info("  [feature_flags] Default flags ensured")
    finally:
        db.close()


def run_db_seeder_extras():
    """Seed evidence_societies from db_seeder.py.

    evidence_societies (whitelisted medical societies) is read live during
    guideline appraisal/whitelisting. Idempotent — safe on every deploy.
    """
    try:
        from app.db.database import SessionLocal
        from app.services.db_seeder import seed_evidence_societies

        db = SessionLocal()
        try:
            society_count = seed_evidence_societies(db)
            logger.info(f"  [db_seeder_extras] Seeded: {society_count} evidence societies")
        finally:
            db.close()
    except Exception as e:
        logger.warning(f"  [db_seeder_extras] Seed failed (non-fatal): {e}")
        # Non-fatal: hallucination_firewall.py has hardcoded
        # DEFAULT_WHITELISTED_SOCIETIES — DB-backed list is an enhancement.


# Distinct from the migration lock (alembic/env.py: 778801) and the scheduler
# lock (background_scheduler.py: 81810061).
_SEED_LOCK_ID = 778802


@contextlib.contextmanager
def _seed_lock():
    """Serialise boot seeding across app instances.

    start.sh runs `python -m app.seeds.run_all` on EVERY instance, after the
    alembic advisory lock has already been released. At one instance that was
    harmless. Scaling out makes two containers seed the same tables at the same
    moment, and only 2 of the 7 seed modules check for existing rows — so the
    rest can duplicate.

    Same pattern the repo already uses for migrations: a blocking, session-scoped
    Postgres advisory lock. The second instance waits, then finds the work done.
    The lock auto-releases if the holder's connection drops, so a crashed seeder
    cannot deadlock a boot.

    Required reference seeds already gate startup in start.sh. If their shared
    lock cannot be acquired, refuse this startup before running any seed body;
    continuing unlocked would invalidate the cross-instance guarantee.
    """
    conn = None
    try:
        from app.db.database import engine

        conn = engine.connect()
        conn.exec_driver_sql("SET lock_timeout = '120s'")
        conn.exec_driver_sql(f"SELECT pg_advisory_lock({_SEED_LOCK_ID})")
        logger.info("=== seed lock acquired (%s) ===", _SEED_LOCK_ID)
    except Exception as e:  # noqa: BLE001
        logger.error("seed lock unavailable; refusing uncoordinated startup (%s)", type(e).__name__)
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
            conn = None
        raise
    try:
        yield
    finally:
        if conn is not None:
            try:
                conn.exec_driver_sql(f"SELECT pg_advisory_unlock({_SEED_LOCK_ID})")
            except Exception:  # noqa: BLE001
                pass
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def _run_all_seeds() -> bool:
    """Returns True when a seed step failed."""
    failed = False

    logger.info("=== Seeding exercise_library (~1475 exercises, 14 registries) ===")
    try:
        run_exercise_seeder()
    except Exception as e:
        logger.error(f"Exercise seeding failed: {e}")
        failed = True

    logger.info("=== Seeding v6.1 tables ===")
    try:
        run_v61_seeds()
    except Exception as e:
        logger.error(f"v6.1 seeding failed: {e}")
        failed = True

    logger.info("=== Seeding feature flags ===")
    # Fatal like the clinical seeds: a missing safety flag is the silent
    # failure this step exists to end, so a boot that could not seed it says so.
    try:
        run_feature_flag_seed()
    except Exception as e:
        logger.error(f"Feature flag seeding failed: {e}")
        failed = True

    logger.info("=== Seeding DB registry extras ===")
    run_db_seeder_extras()

    logger.info("=== Seeding end-to-end test accounts ===")
    # Non-fatal by contract: test accounts are a convenience, never a reason to
    # block the container from starting. seed() already swallows its own errors;
    # this wrap also guards the import line so nothing here can fail the boot.
    try:
        run_test_user_seed()
    except Exception as e:
        logger.error(f"  [test_users] seed wrapper failed (non-fatal): {e}")

    if failed:
        logger.error("=== SEEDS INCOMPLETE — check errors above ===")
    else:
        logger.info("=== All seeds complete ===")
    # RETURN, do not exit: the caller owns the exit code, and the seed lock must
    # be released by the context manager on the way out. sys.exit() here would
    # also have raised NameError, since `sys` is imported by the entry point only.
    return failed


if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO)
    with _seed_lock():
        if _run_all_seeds():
            sys.exit(1)
