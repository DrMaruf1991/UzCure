"""v973_mdt_teams_clinic_id — add clinic_id tenancy column to mdt_teams.

MDT teams used to derive tenancy from `patients.clinic_id`. With multi-clinic
patient enrollments (patient may have separate Patient rows per clinic), the
patient-derived tenancy no longer identifies which clinic owns the discussion.
A doctor at clinic 2 may convene an MDT about a patient who is also enrolled
elsewhere; the team belongs to the lead doctor's current clinic.

This migration:
  * Adds `mdt_teams.clinic_id INT NOT NULL REFERENCES clinics(id) ON DELETE CASCADE`.
  * Backfills `clinic_id` from the existing `patients.clinic_id` of each team's
    patient (the only signal available pre-migration).
  * Adds `(clinic_id, patient_id)` composite index for member/lead lookup.

After this, every `/mdt/teams` query must filter `mdt_teams.clinic_id` first
and never rely on `Patient.clinic_id`.
"""
from alembic import op
import sqlalchemy as sa


revision = "v973_mdt_teams_clinic_id"
down_revision = "v972_notifications_trilingual_templates"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # `mdt_teams.clinic_id` was created at runtime via an ad-hoc ALTER TABLE
    # in an earlier app boot (nullable, no FK, no index). This migration
    # promotes it to a first-class tenancy column: backfill, NOT NULL, FK,
    # composite index.
    bind = op.get_bind()
    has_column = bind.execute(
        sa.text(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name='mdt_teams' AND column_name='clinic_id'"
        )
    ).first() is not None
    if not has_column:
        op.add_column(
            "mdt_teams",
            sa.Column("clinic_id", sa.Integer(), nullable=True),
        )

    # PRIMARY: resolve clinic from the lead doctor's active clinic membership.
    # The docstring establishes that "the team belongs to the lead doctor's
    # current clinic" — this is the authoritative signal.  Prefer the primary
    # membership when the doctor belongs to multiple clinics.
    op.execute(
        """
        UPDATE mdt_teams
        SET clinic_id = dcm.clinic_id
        FROM (
            SELECT DISTINCT ON (doctor_user_id)
                   doctor_user_id,
                   clinic_id
            FROM   doctor_clinic_memberships
            WHERE  status = 'active'
            ORDER  BY doctor_user_id,
                      is_primary_membership DESC,  -- primary first
                      joined_at DESC               -- most-recent join as tiebreak
        ) dcm
        WHERE dcm.doctor_user_id = mdt_teams.lead_doctor_id
          AND mdt_teams.clinic_id IS NULL
        """
    )

    # SECONDARY: for teams whose lead doctor has no active membership record,
    # fall back to the patient's clinic_id (the only other signal available
    # pre-migration, per the migration docstring).
    op.execute(
        """
        UPDATE mdt_teams
        SET clinic_id = patients.clinic_id
        FROM patients
        WHERE patients.id = mdt_teams.patient_id
          AND mdt_teams.clinic_id IS NULL
        """
    )

    # GUARD: any remaining NULL means no trustworthy clinic can be determined.
    # Defaulting to a literal clinic ID would silently expose data across
    # clinic boundaries — fail loudly instead so the operator can investigate.
    bind = op.get_bind()
    null_count = bind.execute(
        sa.text("SELECT count(*) FROM mdt_teams WHERE clinic_id IS NULL")
    ).scalar()
    if null_count:
        raise RuntimeError(
            f"v973 backfill: {null_count} mdt_teams row(s) still have "
            "clinic_id = NULL after lead-doctor and patient resolution. "
            "Inspect these rows and assign the correct clinic before "
            "re-running this migration. "
            "Query: SELECT id, patient_id, lead_doctor_id FROM mdt_teams "
            "WHERE clinic_id IS NULL;"
        )

    op.alter_column("mdt_teams", "clinic_id", nullable=False)

    has_fk = bind.execute(
        sa.text(
            "SELECT 1 FROM information_schema.table_constraints "
            "WHERE table_name='mdt_teams' AND constraint_name='fk_mdt_teams_clinic_id'"
        )
    ).first() is not None
    if not has_fk:
        op.create_foreign_key(
            "fk_mdt_teams_clinic_id",
            "mdt_teams",
            "clinics",
            ["clinic_id"],
            ["id"],
            ondelete="CASCADE",
        )

    has_index = bind.execute(
        sa.text(
            "SELECT 1 FROM pg_indexes "
            "WHERE tablename='mdt_teams' AND indexname='ix_mdt_teams_clinic_patient'"
        )
    ).first() is not None
    if not has_index:
        op.create_index(
            "ix_mdt_teams_clinic_patient",
            "mdt_teams",
            ["clinic_id", "patient_id"],
        )


def downgrade() -> None:
    # Undo only what this revision made. The column itself belongs to v954 (an
    # earlier revision of the same chain): dropping it here took v954's index and
    # foreign key with it, so v954's downgrade then failed (E5 downgrade chain).
    op.drop_index("ix_mdt_teams_clinic_patient", table_name="mdt_teams")
    op.drop_constraint("fk_mdt_teams_clinic_id", "mdt_teams", type_="foreignkey")
    op.alter_column("mdt_teams", "clinic_id", nullable=True)
