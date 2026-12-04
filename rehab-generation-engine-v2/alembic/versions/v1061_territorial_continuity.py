"""v1061: territorial continuity of care — hierarchy, organisations, assignments.

Adds the domain that lets UzCure connect specialist treatment in a centre with
the patient's home community. A patient treated in Tashkent whose home is a
rural catchment in Samarkand now has a resolvable territorial care team, and the
system can answer "who is responsible for this patient now?" at every stage of
the hospital-to-home transition.

Six net-new tables. Nothing existing is altered, so the migration is additive
and reversible:

  territory_levels               configurable hierarchy rungs (no fixed depth)
  territories                    places, self-referencing by parent
  care_organizations             primary-care organisations serving a territory
  care_organization_members      clinician membership, with cover/absence dating
  territorial_assignments        responsibility for a patient, effective-dated
  territorial_assignment_events  the chain of custody for that responsibility

`territories.code` is deliberately the same vocabulary as the existing
`patients.region_code` ("samarkand_rural_03"), so existing patients resolve
without backfilling the patient table.

The partial unique index on territorial_assignments is the load-bearing
constraint: exactly one row per patient may be `active`, while superseded and
closed rows remain for history. A plain unique index would forbid the history
this table exists to keep.

Models live at app/models/territory.py.

Revision ID: v1061_territorial_continuity
Revises: v1060_encrypt_rehab_diagnosis
Create Date: 2026-08-14
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "v1061_territorial_continuity"
down_revision = "v1060_encrypt_rehab_diagnosis"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "territory_levels",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("code", sa.String(length=50), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("depth", sa.Integer(), nullable=False),
        sa.Column("is_reportable", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("code", name="uq_territory_levels_code"),
    )
    op.create_index("ix_territory_levels_depth", "territory_levels", ["depth"])
    op.create_index("ix_territory_levels_depth_code", "territory_levels", ["depth", "code"])

    op.create_table(
        "territories",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("code", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("level_id", sa.Integer(), sa.ForeignKey("territory_levels.id"), nullable=False),
        sa.Column("parent_id", sa.Integer(), sa.ForeignKey("territories.id"), nullable=True),
        sa.Column("settlement_type", sa.String(length=20), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("code", name="uq_territories_code"),
    )
    op.create_index("ix_territories_level_id", "territories", ["level_id"])
    op.create_index("ix_territories_parent_id", "territories", ["parent_id"])
    op.create_index("ix_territories_settlement_type", "territories", ["settlement_type"])
    op.create_index("ix_territories_is_active", "territories", ["is_active"])

    op.create_table(
        "care_organizations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("code", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("territory_id", sa.Integer(), sa.ForeignKey("territories.id"), nullable=False),
        sa.Column("org_type", sa.String(length=50), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("code", name="uq_care_organizations_code"),
    )
    op.create_index("ix_care_organizations_territory_id", "care_organizations", ["territory_id"])
    op.create_index("ix_care_organizations_is_active", "care_organizations", ["is_active"])

    op.create_table(
        "care_organization_members",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("care_organizations.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("member_role", sa.String(length=30), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("covering_for_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("effective_from", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("effective_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_org_members_organization_id", "care_organization_members", ["organization_id"])
    op.create_index("ix_org_members_user_id", "care_organization_members", ["user_id"])
    op.create_index("ix_org_members_member_role", "care_organization_members", ["member_role"])
    op.create_index("ix_org_members_is_active", "care_organization_members", ["is_active"])
    op.create_index("ix_org_members_covering_for", "care_organization_members", ["covering_for_user_id"])
    op.create_index("ix_org_members_effective_to", "care_organization_members", ["effective_to"])
    op.create_index(
        "ix_org_members_org_role_active",
        "care_organization_members",
        ["organization_id", "member_role", "is_active"],
    )

    op.create_table(
        "territorial_assignments",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("territory_id", sa.Integer(), sa.ForeignKey("territories.id"), nullable=False),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("care_organizations.id"), nullable=False),
        sa.Column("gp_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("nurse_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("handover_state", sa.String(length=40), nullable=False, server_default="treatment_center"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("resolved_by", sa.String(length=30), nullable=False, server_default="region_code"),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("first_contact_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("effective_from", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("effective_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("supersedes_id", sa.Integer(), sa.ForeignKey("territorial_assignments.id"), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    for column in ("patient_id", "territory_id", "organization_id", "gp_user_id", "nurse_user_id",
                   "handover_state", "status", "effective_from", "effective_to"):
        op.create_index(f"ix_territorial_assignments_{column}", "territorial_assignments", [column])
    op.create_index(
        "ix_territorial_assignments_org_state", "territorial_assignments", ["organization_id", "handover_state"]
    )
    op.create_index(
        "ix_territorial_assignments_nurse_status", "territorial_assignments", ["nurse_user_id", "status"]
    )
    op.create_index(
        "ix_territorial_assignments_gp_status", "territorial_assignments", ["gp_user_id", "status"]
    )
    # The invariant: at most one live assignment per patient, so two teams can
    # never both believe they own the same person. History rows are exempt.
    op.create_index(
        "uq_territorial_assignment_active_patient",
        "territorial_assignments",
        ["patient_id"],
        unique=True,
        sqlite_where=sa.text("status = 'active'"),
        postgresql_where=sa.text("status = 'active'"),
    )

    op.create_table(
        "territorial_assignment_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("assignment_id", sa.Integer(), sa.ForeignKey("territorial_assignments.id"), nullable=False),
        sa.Column("patient_id", sa.Integer(), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("old_value", sa.String(length=120), nullable=True),
        sa.Column("new_value", sa.String(length=120), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("actor_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("happened_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    for column in ("assignment_id", "patient_id", "event_type", "actor_user_id", "happened_at"):
        op.create_index(
            f"ix_territorial_assignment_events_{column}", "territorial_assignment_events", [column]
        )
    op.create_index(
        "ix_territorial_assignment_events_patient_time",
        "territorial_assignment_events",
        ["patient_id", "happened_at"],
    )


def downgrade() -> None:
    op.drop_table("territorial_assignment_events")
    op.drop_table("territorial_assignments")
    op.drop_table("care_organization_members")
    op.drop_table("care_organizations")
    op.drop_table("territories")
    op.drop_table("territory_levels")
