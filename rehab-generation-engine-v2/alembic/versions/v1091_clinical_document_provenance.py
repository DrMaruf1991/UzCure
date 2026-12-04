"""Persist uploaded clinical-document provenance for generation.

Revision ID: v1091_clinical_document_provenance
Revises: v1090_generation_failure_family_classification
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


_frozen_module = _frozen("rls_20261005")
apply_rls_policies = _frozen_module.apply_rls_policies

revision = "v1091_clinical_document_provenance"
down_revision = "v1090_generation_failure_family_classification"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "clinical_documents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "patient_id",
            sa.Integer(),
            sa.ForeignKey("patients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "clinic_id",
            sa.Integer(),
            sa.ForeignKey("clinics.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "uploaded_by_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("document_kind", sa.String(30), nullable=False),
        # EncryptedString/EncryptedText are stored as ciphertext in these SQL
        # primitives; the ORM decorators perform encryption/decryption.
        sa.Column("original_filename", sa.String(2048), nullable=False),
        sa.Column("content_type", sa.String(255), nullable=False),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("extraction_method", sa.String(40), nullable=False),
        sa.Column("extracted_text", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "patient_id",
            "sha256",
            name="uq_clinical_documents_patient_sha256",
        ),
    )
    op.create_index(
        "ix_clinical_documents_patient_id", "clinical_documents", ["patient_id"]
    )
    op.create_index(
        "ix_clinical_documents_clinic_id", "clinical_documents", ["clinic_id"]
    )
    op.create_index(
        "ix_clinical_documents_uploaded_by_user_id",
        "clinical_documents",
        ["uploaded_by_user_id"],
    )

    op.add_column(
        "plan_generation_jobs",
        sa.Column(
            "document_id",
            sa.Integer(),
            sa.ForeignKey("clinical_documents.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_plan_generation_jobs_document_id",
        "plan_generation_jobs",
        ["document_id"],
    )

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        apply_rls_policies(bind)


def downgrade() -> None:
    op.drop_index(
        "ix_plan_generation_jobs_document_id", table_name="plan_generation_jobs"
    )
    op.drop_column("plan_generation_jobs", "document_id")
    op.drop_table("clinical_documents")
