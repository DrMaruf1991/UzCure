"""v1077_exchange_governance

Governed cross-hospital exchange (v7 sections 18 and 76).

`cross_clinic_access` already recorded the care-relationship link -- one viewing
clinic, one patient, revocable. These add the three links that were missing:

    organization_trust      may these two organisations exchange AT ALL, and in
                            which categories? Directed, because agreeing to
                            disclose is not agreeing to receive.
    disclosure_grants       under what legal basis, for which patient, covering
                            which categories, until when.
    disclosure_access_log   what was actually READ. A grant never exercised and
                            one exercised two hundred times are identical
                            without this, and §76 requires access to be audited.

None of these carry a single clinic_id, deliberately. Every row names two
organisations because that is what the relationship IS; a tenancy filter on one
of them would hide the row from the other party. Same reasoning as
cross_clinic_access and care_transition_packets.

Revision ID: v1077_exchange_governance
Revises: v1076_billing_rules
"""

import sqlalchemy as sa
from alembic import op

revision = "v1077_exchange_governance"
down_revision = "v1076_billing_rules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "organization_trust",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "disclosing_clinic_id",
            sa.Integer(),
            sa.ForeignKey("clinics.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "receiving_clinic_id",
            sa.Integer(),
            sa.ForeignKey("clinics.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("permitted_scopes", sa.JSON(), nullable=False),
        sa.Column(
            "effective_from",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("effective_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("established_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("agreement_reference", sa.String(length=200), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'active', 'suspended', 'revoked')", name="ck_org_trust_status"
        ),
        sa.CheckConstraint(
            "disclosing_clinic_id <> receiving_clinic_id", name="ck_org_trust_distinct"
        ),
    )
    op.create_index(
        "ix_organization_trust_disclosing_clinic_id", "organization_trust", ["disclosing_clinic_id"]
    )
    op.create_index(
        "ix_organization_trust_receiving_clinic_id", "organization_trust", ["receiving_clinic_id"]
    )
    op.create_index("ix_organization_trust_status", "organization_trust", ["status"])
    op.create_index(
        "ix_org_trust_pair",
        "organization_trust",
        ["disclosing_clinic_id", "receiving_clinic_id", "status"],
    )

    op.create_table(
        "disclosure_grants",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "disclosing_clinic_id",
            sa.Integer(),
            sa.ForeignKey("clinics.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "receiving_clinic_id",
            sa.Integer(),
            sa.ForeignKey("clinics.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("requesting_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("legal_basis", sa.String(length=30), nullable=False),
        sa.Column("consent_record_id", sa.Integer(), nullable=True),
        sa.Column("requested_scopes", sa.JSON(), nullable=False),
        sa.Column("granted_scopes", sa.JSON(), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("break_glass_justification", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'granted', 'denied', 'revoked', 'expired')",
            name="ck_disclosure_status",
        ),
        sa.CheckConstraint(
            "legal_basis IN ('consent', 'vital_interest', 'legal_obligation', 'break_glass')",
            name="ck_disclosure_legal_basis",
        ),
    )
    op.create_index("ix_disclosure_grants_patient_id", "disclosure_grants", ["patient_id"])
    op.create_index(
        "ix_disclosure_grants_disclosing_clinic_id", "disclosure_grants", ["disclosing_clinic_id"]
    )
    op.create_index(
        "ix_disclosure_grants_receiving_clinic_id", "disclosure_grants", ["receiving_clinic_id"]
    )
    op.create_index(
        "ix_disclosure_grants_requesting_user_id", "disclosure_grants", ["requesting_user_id"]
    )
    op.create_index("ix_disclosure_grants_legal_basis", "disclosure_grants", ["legal_basis"])
    op.create_index("ix_disclosure_grants_status", "disclosure_grants", ["status"])
    op.create_index(
        "ix_disclosure_lookup", "disclosure_grants", ["patient_id", "receiving_clinic_id", "status"]
    )

    op.create_table(
        "disclosure_access_log",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "grant_id",
            sa.Integer(),
            sa.ForeignKey("disclosure_grants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("accessed_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("receiving_clinic_id", sa.Integer(), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column("scope", sa.String(length=40), nullable=False),
        sa.Column("legal_basis", sa.String(length=30), nullable=False),
        sa.Column("record_count", sa.Integer(), nullable=True),
        sa.Column(
            "accessed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_disclosure_access_log_grant_id", "disclosure_access_log", ["grant_id"])
    op.create_index("ix_disclosure_access_log_patient_id", "disclosure_access_log", ["patient_id"])
    op.create_index(
        "ix_disclosure_access_log_accessed_by_user_id",
        "disclosure_access_log",
        ["accessed_by_user_id"],
    )
    op.create_index(
        "ix_disclosure_access_log_receiving_clinic_id",
        "disclosure_access_log",
        ["receiving_clinic_id"],
    )
    op.create_index("ix_disclosure_access_log_scope", "disclosure_access_log", ["scope"])
    op.create_index(
        "ix_disclosure_access_grant_at", "disclosure_access_log", ["grant_id", "accessed_at"]
    )


def downgrade() -> None:
    op.drop_table("disclosure_access_log")
    op.drop_table("disclosure_grants")
    op.drop_table("organization_trust")
