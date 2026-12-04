"""add nurse_visits.assigned_nurse_user_id (FK) + backfill from name hash

D-04: visits were linked to a nurse by the DECRYPTED full-name string
(NurseVisit.assigned_nurse == current_user.full_name). Fragile: a rename orphans
visits, same-name nurses collide, and PHI (name) is used as a join key.

This adds a proper FK (assigned_nurse_user_id -> users.id, nullable, indexed) and
backfills it by matching User.full_name_hash (the existing canonical-PHI SHA-256,
auto-maintained on flush) against hash_field(assigned_nurse), restricted to
role='nurse'. No decryption needed; deterministic.

The legacy `assigned_nurse` string column is KEPT (back-compat; creates still set it).
Reads prefer the FK and fall back to the name (expand-then-contract). Additive +
nullable + idempotent (expand-safe).

Revision ID: v1003_nurse_visit_assigned_user
Revises: v1002_nurse_visit_started_at
Create Date: 2026-06-13
"""
from alembic import op
import sqlalchemy as sa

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


revision = "v1003_nurse_visit_assigned_user"
down_revision = "v1002_nurse_visit_started_at"
branch_labels = None
depends_on = None


def _has_column(table, column):
    bind = op.get_bind()
    insp = sa.inspect(bind)
    try:
        cols = [c["name"] for c in insp.get_columns(table)]
    except Exception:
        return False
    return column in cols


def _has_index(table, index_name):
    bind = op.get_bind()
    insp = sa.inspect(bind)
    try:
        idx = [i["name"] for i in insp.get_indexes(table)]
    except Exception:
        return False
    return index_name in idx


def upgrade() -> None:
    # 1) add the FK column (nullable, additive) — idempotent
    if not _has_column("nurse_visits", "assigned_nurse_user_id"):
        op.add_column(
            "nurse_visits",
            sa.Column("assigned_nurse_user_id", sa.Integer(), nullable=True),
        )
    # 2) index it for the per-nurse filter — idempotent
    if not _has_index("nurse_visits", "ix_nurse_visits_assigned_nurse_user_id"):
        op.create_index(
            "ix_nurse_visits_assigned_nurse_user_id",
            "nurse_visits",
            ["assigned_nurse_user_id"],
        )
    # 3) FK constraint (best-effort; skip if it already exists or backend can't introspect)
    bind = op.get_bind()
    insp = sa.inspect(bind)
    try:
        fks = [fk.get("name") for fk in insp.get_foreign_keys("nurse_visits")]
    except Exception:
        fks = []
    if "fk_nurse_visits_assigned_nurse_user_id_users" not in fks:
        try:
            op.create_foreign_key(
                "fk_nurse_visits_assigned_nurse_user_id_users",
                "nurse_visits",
                "users",
                ["assigned_nurse_user_id"],
                ["id"],
                ondelete="SET NULL",
            )
        except Exception:
            # Some environments (e.g. partial create_all order) may not allow the FK
            # at migration time; the column + index are the functional requirement.
            pass

    # 4) BACKFILL: match assigned_nurse (plaintext name) -> users.full_name_hash where role='nurse'.
    #    Uses the app's hash_field so the hash matches exactly. No decryption.
    try:
        _frozen_module = _frozen("encryption_20261005")
        hash_field = _frozen_module.hash_field
    except Exception:
        hash_field = None

    if hash_field is not None:
        # pull distinct assigned_nurse values that are not yet linked
        rows = bind.execute(
            sa.text(
                "SELECT DISTINCT assigned_nurse FROM nurse_visits "
                "WHERE assigned_nurse IS NOT NULL AND assigned_nurse_user_id IS NULL"
            )
        ).fetchall()
        for (name,) in rows:
            if not name:
                continue
            nh = hash_field(name)
            user = bind.execute(
                sa.text(
                    "SELECT id FROM users WHERE full_name_hash = :h AND role = 'nurse' "
                    "ORDER BY id LIMIT 1"
                ),
                {"h": nh},
            ).fetchone()
            if user:
                bind.execute(
                    sa.text(
                        "UPDATE nurse_visits SET assigned_nurse_user_id = :uid "
                        "WHERE assigned_nurse = :name AND assigned_nurse_user_id IS NULL"
                    ),
                    {"uid": user[0], "name": name},
                )


def downgrade() -> None:
    # reverse, best-effort + idempotent
    bind = op.get_bind()
    insp = sa.inspect(bind)
    try:
        fks = [fk.get("name") for fk in insp.get_foreign_keys("nurse_visits")]
    except Exception:
        fks = []
    if "fk_nurse_visits_assigned_nurse_user_id_users" in fks:
        try:
            op.drop_constraint(
                "fk_nurse_visits_assigned_nurse_user_id_users",
                "nurse_visits",
                type_="foreignkey",
            )
        except Exception:
            pass
    if _has_index("nurse_visits", "ix_nurse_visits_assigned_nurse_user_id"):
        op.drop_index("ix_nurse_visits_assigned_nurse_user_id", table_name="nurse_visits")
    if _has_column("nurse_visits", "assigned_nurse_user_id"):
        op.drop_column("nurse_visits", "assigned_nurse_user_id")
