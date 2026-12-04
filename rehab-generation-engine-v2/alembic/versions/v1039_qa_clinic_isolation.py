"""v1039: move the seeded QA accounts into their own clinic (replaces v1038).

v1038 took production down for ~50 minutes and was reverted. This is a rewrite,
not a retry. See docs/incidents/2026-07-22-demo-data-purge.md and the revert
commit for the full account.

WHAT v1038 DID WRONG. It matched "link columns" by NAME across the 65 tables
carrying clinic_id, assuming every column called `plan_id` meant `rehab_plans.id`.
Measured against a production-shaped schema, that assumption is wrong in both
directions:

    21 columns are named plan_id
     7 of them are UUID and are not plan references at all
       (adverse_event_feedback, doctor_signoffs, evidence_ledger,
        plan_expiration, plan_item_evidence, plan_lineage,
        safe_fallback_used_log)
    15 real FKs point at rehab_plans.id
     2 of those are named something else entirely
       (mdt_case_decisions.linked_plan_id, rehab_plans.parent_plan_id)

The first group produced `operator does not exist: uuid = integer`, which
aborted the migration, aborted `alembic upgrade head`, and made start.sh kill the
container on every boot. The second group would have silently stranded rows in
the old clinic even if the first had not crashed.

THIS VERSION DERIVES EVERY RELATIONSHIP FROM pg_catalog FOREIGN KEYS. A column
is followed only if a FOREIGN KEY constraint says it references the parent we are
moving. Names are never consulted, so a UUID column cannot be mistaken for a
plan reference and a differently-named FK cannot be missed.

WHY CI COULD NOT CATCH v1038, AND WHAT CHANGED. The dangerous code path is
DATA-dependent: v1038 returned early when no seeded accounts existed, and CI runs
migrations against an empty database, so the UPDATE loop never executed. A
schema-shaped test database is not sufficient; it must also hold rows. See
tests/migrations/test_v1039_qa_clinic_isolation.py, which seeds the exact shape
(including a UUID plan_id row) before running this migration.

Postgres-only. SQLite test DBs build from the models via create_all.

Revision ID: v1039_qa_clinic_isolation
Revises: v1038_llm_api_key_varchar_or_head
Create Date: 2026-07-22
"""

from __future__ import annotations

import logging

import sqlalchemy as sa
from alembic import op

def _frozen(name):
    """A helper frozen in alembic/frozen (DD-9): never the live application module."""
    import importlib.util
    import sys
    from pathlib import Path

    key = f"alembic_frozen_{name}"
    if key not in sys.modules:
        path = Path(__file__).resolve().parents[1] / "frozen" / f"{name}.py"
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


revision = "v1039_qa_clinic_isolation"
down_revision = "v1037_rehab_sessions"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.v1039")

QA_SLUG = "qa"
QA_NAME = "QA / Test Clinic"

#: Kept in sync with seeds/seed_test_users.TEST_USERS. Selection is by
#: phone_hash: ids differ per environment and display names are editable.
SEED_PHONES = (
    "+998901234567",  # doctor
    "+998901234501",  # clinic_admin
    "+998901234503",  # nurse
    "+998901234502",  # patient
    "+998901234504",  # caregiver
    "+998901234506",  # admin
)

#: Parents whose descendants follow the accounts into the QA clinic.
ROOTS = ("users", "patients", "rehab_plans")

#: A relationship graph this small means FK discovery is broken (the failure mode
#: that made purge_patients unsafe: information_schema returns 0 rows for a
#: non-owning role). Production has 234 FKs in total; these three roots account
#: for well over 60. Refusing beats moving rows on a graph we cannot trust.
MIN_EXPECTED_FKS = 20


def _referencing_fks(bind, parent_table: str, parent_column: str = "id"):
    """[(child_table, child_column)] for single-column FKs referencing parent.

    Reads pg_catalog. NOT information_schema: those views are filtered to the
    connecting role's ownership, and under the least-privilege application role
    they return an empty set — indistinguishable from "nothing references this",
    which is exactly how a cascade silently does nothing.
    """
    rows = bind.execute(
        sa.text(
            """
            SELECT c.conrelid::regclass::text, a.attname
            FROM pg_constraint c
            JOIN pg_class child   ON child.oid  = c.conrelid
            JOIN pg_namespace cns ON cns.oid    = child.relnamespace
            JOIN pg_class parent  ON parent.oid = c.confrelid
            JOIN pg_namespace pns ON pns.oid    = parent.relnamespace
            JOIN pg_attribute pa  ON pa.attrelid = c.confrelid AND pa.attnum = c.confkey[1]
            JOIN pg_attribute a   ON a.attrelid  = c.conrelid  AND a.attnum  = c.conkey[1]
            WHERE c.contype = 'f'
              AND cns.nspname = 'public' AND pns.nspname = 'public'
              AND parent.relname = :p AND pa.attname = :c
              AND array_length(c.conkey, 1) = 1
            ORDER BY 1, 2
            """
        ),
        {"p": parent_table, "c": parent_column},
    ).fetchall()
    return [(r[0], r[1]) for r in rows]


def _has_clinic_id(bind, table: str) -> bool:
    return bool(
        bind.execute(
            sa.text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name=:t AND column_name='clinic_id'"
            ),
            {"t": table},
        ).scalar()
    )


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    _frozen_module = _frozen("encryption_20261005")
    hash_field = _frozen_module.hash_field

    hashes = [hash_field(p) for p in SEED_PHONES]

    # 1) QA clinic, idempotent.
    qa_id = bind.execute(
        sa.text("SELECT id FROM clinics WHERE slug = :s"), {"s": QA_SLUG}
    ).scalar()
    if qa_id is None:
        cols = {
            r[0]
            for r in bind.execute(
                sa.text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name='clinics' AND table_schema='public'"
                )
            )
        }
        fields = {"name": QA_NAME, "slug": QA_SLUG}
        if "country" in cols:
            fields["country"] = "UZ"
        if "is_active" in cols:
            fields["is_active"] = True
        qa_id = bind.execute(
            sa.text(
                f"INSERT INTO clinics ({', '.join(fields)}) "
                f"VALUES ({', '.join(':' + k for k in fields)}) RETURNING id"
            ),
            fields,
        ).scalar()
        logger.info("v1039: created QA clinic id=%s", qa_id)

    # 2) Subjects, resolved from the database rather than assumed.
    user_ids = [
        r[0]
        for r in bind.execute(
            sa.text("SELECT id FROM users WHERE phone_hash = ANY(:h)"), {"h": hashes}
        )
    ]
    if not user_ids:
        logger.info("v1039: no seeded accounts; QA clinic ensured, nothing to move")
        return

    patient_ids = [
        r[0]
        for r in bind.execute(
            sa.text("SELECT id FROM patients WHERE user_id = ANY(:u)"), {"u": user_ids}
        )
    ]
    plan_ids = (
        [
            r[0]
            for r in bind.execute(
                sa.text("SELECT id FROM rehab_plans WHERE patient_id = ANY(:p)"),
                {"p": patient_ids},
            )
        ]
        if patient_ids
        else []
    )
    subjects = {"users": user_ids, "patients": patient_ids, "rehab_plans": plan_ids}

    # 3) Relationship graph, from FOREIGN KEYS ONLY.
    graph: dict[str, list[tuple[str, str]]] = {}
    total_fks = 0
    for root in ROOTS:
        fks = _referencing_fks(bind, root)
        graph[root] = fks
        total_fks += len(fks)
    if total_fks < MIN_EXPECTED_FKS:
        raise RuntimeError(
            f"v1039: FK discovery found only {total_fks} referencing keys across "
            f"{ROOTS} (floor {MIN_EXPECTED_FKS}). This is the signature of "
            f"privilege-filtered discovery. Refusing to move rows on an "
            f"untrustworthy graph."
        )
    logger.info(
        "v1039: %d referencing FKs across %s; moving users=%d patients=%d plans=%d",
        total_fks, ROOTS, len(user_ids), len(patient_ids), len(plan_ids),
    )

    # 4) Move the roots themselves, then every FK-linked child that is tenanted.
    moved: dict[str, int] = {}

    def _move(table: str, where_sql: str, params: dict) -> None:
        if not _has_clinic_id(bind, table):
            return  # untenanted: it has no clinic to move between
        params = {**params, "qa": qa_id}
        n = bind.execute(
            sa.text(
                f"UPDATE {table} SET clinic_id = :qa "
                f"WHERE clinic_id IS DISTINCT FROM :qa AND ({where_sql})"
            ),
            params,
        ).rowcount
        if n:
            moved[table] = moved.get(table, 0) + n

    _move("users", "id = ANY(:ids)", {"ids": user_ids})
    if patient_ids:
        _move("patients", "id = ANY(:ids)", {"ids": patient_ids})
    if plan_ids:
        _move("rehab_plans", "id = ANY(:ids)", {"ids": plan_ids})

    for root, fks in graph.items():
        ids = subjects[root]
        if not ids:
            continue
        for child, col in fks:
            if child in ROOTS:
                continue  # roots handled above by primary key
            _move(child, f"{col} = ANY(:ids)", {"ids": ids})

    for t, n in sorted(moved.items()):
        logger.info("v1039:   %-34s %d row(s) -> QA", t, n)

    # 5) Enforcement. Separation without this is cosmetic: authorization filters
    #    on the clinic RESOLVED from the request, so a seeded account on the
    #    shared hostname still lands in `default` and still reads its patients.
    #    Owned by the migration, not the seeder: production runs
    #    SEED_TEST_USERS=false, so seed() returns before it could enable this.
    _enable_scoped_membership_enforcement(bind, user_ids)


ENFORCE_CLINIC_MEMBERSHIP_FLAG = "enforce_clinic_membership"


def merge_whitelist(existing_json, user_ids):
    """Existing ids UNION the QA accounts. Only ever widens.

    An unparseable existing value is REPLACED, not propagated: is_enabled treats
    malformed JSON as deny, so keeping it would lock the QA accounts out of every
    clinic instead of scoping them to one.
    """
    import json

    existing = []
    if existing_json:
        try:
            existing = [int(x) for x in json.loads(existing_json)]
        except (ValueError, TypeError):
            existing = []
    return json.dumps(sorted(set(existing) | set(user_ids)))


def _enable_scoped_membership_enforcement(bind, user_ids) -> None:
    """Whitelisted to the QA accounts, NEVER global.

    Real patient users may have no `patients` enrolment row, and the membership
    check resolves patient access as `enrollment is not None`. Enabling this for
    everyone would 403 every one of them.
    """
    cols = {
        r[0]
        for r in bind.execute(
            sa.text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name='feature_flags' AND table_schema='public'"
            )
        )
    }
    if not cols:
        logger.warning("v1039: feature_flags absent — accounts separated but NOT refused")
        return

    row = bind.execute(
        sa.text("SELECT id, allowed_users FROM feature_flags WHERE name = :n"),
        {"n": ENFORCE_CLINIC_MEMBERSHIP_FLAG},
    ).first()
    payload = merge_whitelist(row[1] if row else None, user_ids)

    if row:
        bind.execute(
            sa.text("UPDATE feature_flags SET enabled = TRUE, allowed_users = :a WHERE id = :i"),
            {"a": payload, "i": row[0]},
        )
        return
    fields = {"name": ENFORCE_CLINIC_MEMBERSHIP_FLAG, "enabled": True, "allowed_users": payload}
    if "description" in cols:
        fields["description"] = (
            "Reject a request whose resolved clinic the user has no membership in. "
            "Scoped to the seeded QA accounts."
        )
    if "rollout_percentage" in cols:
        fields["rollout_percentage"] = 100.0
    bind.execute(
        sa.text(
            f"INSERT INTO feature_flags ({', '.join(fields)}) "
            f"VALUES ({', '.join(':' + k for k in fields)})"
        ),
        fields,
    )


def downgrade() -> None:
    """Return everything in the QA clinic to `default`.

    The clinic row itself is NOT dropped: rows created against it after this ran
    would lose their tenant, and a downgrade that destroys data is worse than one
    that leaves an unused clinic behind. The enforcement flag is disabled rather
    than deleted, so an operator's whitelist survives a down/up cycle.
    """
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    qa_id = bind.execute(sa.text("SELECT id FROM clinics WHERE slug = :s"), {"s": QA_SLUG}).scalar()
    default_id = bind.execute(sa.text("SELECT id FROM clinics WHERE slug = 'default'")).scalar()
    if qa_id is None or default_id is None:
        return

    tables = [
        r[0]
        for r in bind.execute(
            sa.text(
                "SELECT table_name FROM information_schema.columns "
                "WHERE column_name='clinic_id' AND table_schema='public' ORDER BY table_name"
            )
        )
    ]
    for table in tables:
        bind.execute(
            sa.text(f"UPDATE {table} SET clinic_id = :d WHERE clinic_id = :q"),
            {"d": default_id, "q": qa_id},
        )
    bind.execute(
        sa.text("UPDATE feature_flags SET enabled = FALSE WHERE name = :n"),
        {"n": ENFORCE_CLINIC_MEMBERSHIP_FLAG},
    )
    logger.info("v1039: downgraded — QA rows returned to default, enforcement disabled")
