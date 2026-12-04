"""v1135 — a specialty change request carries its own open/resolved state.

External review finding F1 (2026-09-17). An open request was inferred from "the newest
doctor_specialty_audits row is pending_review", so any later audit row closed it — the
automatic confirmation of the doctor's previous pending choice hid a change request from
the doctor, the system admin's queue and review without anyone resolving it.

Backfill, per doctor:
  * every pending_review row starts as superseded;
  * the NEWEST pending_review row is
      approved  if a later row records specialty_change_approved,
      rejected  if a later row records specialty_change_rejected,
      superseded if a later row records a system-admin/clinic-admin assignment,
      open      otherwise — including when only an automatic confirmation or a doctor's own
                declaration followed it, which is exactly the request F1 lost.
"""

import sqlalchemy as sa
from alembic import op

revision = "v1135_specialty_change_request_state"
down_revision = "v1134_messages_attachments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "doctor_specialty_audits", sa.Column("request_state", sa.String(16), nullable=True)
    )
    op.add_column(
        "doctor_specialty_audits",
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "doctor_specialty_audits",
        sa.Column("resolved_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
    )
    op.execute(
        "UPDATE doctor_specialty_audits SET request_state = 'superseded' "
        "WHERE resulting_status = 'pending_review'"
    )
    op.execute(
        """
        WITH newest AS (
            SELECT DISTINCT ON (doctor_id) id, doctor_id, created_at
            FROM doctor_specialty_audits
            WHERE resulting_status = 'pending_review'
            ORDER BY doctor_id, created_at DESC, id DESC
        ),
        resolution AS (
            SELECT n.id,
                   (SELECT a.reason FROM doctor_specialty_audits a
                     WHERE a.doctor_id = n.doctor_id
                       AND (a.created_at, a.id) > (n.created_at, n.id)
                       AND (a.reason IN ('specialty_change_approved', 'specialty_change_rejected')
                            OR a.reason LIKE 'assigned_by_%')
                     ORDER BY a.created_at, a.id
                     LIMIT 1) AS reason
            FROM newest n
        )
        UPDATE doctor_specialty_audits d
        SET request_state = CASE
                WHEN r.reason = 'specialty_change_approved' THEN 'approved'
                WHEN r.reason = 'specialty_change_rejected' THEN 'rejected'
                WHEN r.reason IS NOT NULL THEN 'superseded'
                ELSE 'open'
            END
        FROM resolution r
        WHERE d.id = r.id
        """
    )
    op.create_index(
        "uq_doctor_specialty_audits_one_open_request",
        "doctor_specialty_audits",
        ["doctor_id"],
        unique=True,
        postgresql_where=sa.text("request_state = 'open'"),
    )
    op.create_index(
        "ix_doctor_specialty_audits_request_state_created",
        "doctor_specialty_audits",
        ["request_state", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_doctor_specialty_audits_request_state_created", "doctor_specialty_audits")
    op.drop_index("uq_doctor_specialty_audits_one_open_request", "doctor_specialty_audits")
    for column in ("resolved_by_user_id", "resolved_at", "request_state"):
        op.drop_column("doctor_specialty_audits", column)
