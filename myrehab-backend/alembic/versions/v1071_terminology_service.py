"""v1071_terminology_service

Governed terminology as a platform capability (v7 section 26B).

Seeds the code SYSTEMS — their canonical URIs, publishers and versions are
public facts, not clinical content. It does NOT seed SNOMED CT or LOINC
concepts: those are licensed vocabularies, and inventing plausible codes to make
a table non-empty would put fabricated clinical identity into the record. Those
rows are marked content_is_licensed so validate_code says "cannot be verified
here" instead of implying a code is fine.

UCUM units ARE seeded, limited to the units this system already stores in
patient_lab_results and patient_vital_signs. Those are real UCUM codes for data
already present — normalising what exists, not inventing anything.

Revision ID: v1071_terminology_service
Revises: v1070_patient_teach_back
"""

from datetime import date

import sqlalchemy as sa
from alembic import op

revision = "v1071_terminology_service"
down_revision = "v1070_patient_teach_back"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "terminology_systems",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("uri", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("version", sa.String(length=80), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("publisher", sa.String(length=160), nullable=True),
        sa.Column("source_url", sa.String(length=500), nullable=True),
        sa.Column("effective_date", sa.Date(), nullable=True),
        sa.Column("retired_date", sa.Date(), nullable=True),
        sa.Column("content_is_licensed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("uri", "version", name="uq_terminology_system_uri_version"),
    )
    op.create_index("ix_terminology_systems_uri", "terminology_systems", ["uri"])
    op.create_index("ix_terminology_systems_is_active", "terminology_systems", ["is_active"])

    op.create_table(
        "terminology_concepts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "system_id",
            sa.Integer(),
            sa.ForeignKey("terminology_systems.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("display", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("effective_date", sa.Date(), nullable=True),
        sa.Column("retired_date", sa.Date(), nullable=True),
        sa.Column("replaced_by_code", sa.String(length=64), nullable=True),
        sa.Column("properties", sa.JSON(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("system_id", "code", name="uq_terminology_concept_system_code"),
    )
    op.create_index("ix_terminology_concepts_system_id", "terminology_concepts", ["system_id"])
    op.create_index("ix_terminology_concepts_code", "terminology_concepts", ["code"])
    op.create_index("ix_terminology_concepts_status", "terminology_concepts", ["status"])
    op.create_index(
        "ix_terminology_concept_status", "terminology_concepts", ["system_id", "status"]
    )

    op.create_table(
        "terminology_designations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "concept_id",
            sa.Integer(),
            sa.ForeignKey("terminology_concepts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("language", sa.String(length=16), nullable=False),
        sa.Column("display", sa.String(length=500), nullable=False),
        sa.Column("use", sa.String(length=24), nullable=False, server_default="preferred"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "concept_id", "language", "use", name="uq_terminology_designation_concept_lang_use"
        ),
    )
    op.create_index(
        "ix_terminology_designations_concept_id", "terminology_designations", ["concept_id"]
    )
    op.create_index(
        "ix_terminology_designations_language", "terminology_designations", ["language"]
    )

    op.create_table(
        "terminology_value_sets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("uri", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("version", sa.String(length=80), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("effective_date", sa.Date(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("uri", "version", name="uq_terminology_valueset_uri_version"),
    )
    op.create_index("ix_terminology_value_sets_uri", "terminology_value_sets", ["uri"])

    op.create_table(
        "terminology_value_set_members",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "value_set_id",
            sa.Integer(),
            sa.ForeignKey("terminology_value_sets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "concept_id",
            sa.Integer(),
            sa.ForeignKey("terminology_concepts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.UniqueConstraint("value_set_id", "concept_id", name="uq_terminology_vs_member"),
    )
    op.create_index(
        "ix_terminology_vs_members_vs", "terminology_value_set_members", ["value_set_id"]
    )
    op.create_index(
        "ix_terminology_vs_members_concept", "terminology_value_set_members", ["concept_id"]
    )

    op.create_table(
        "terminology_concept_maps",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "source_system_id",
            sa.Integer(),
            sa.ForeignKey("terminology_systems.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_code", sa.String(length=64), nullable=False),
        sa.Column(
            "target_system_id",
            sa.Integer(),
            sa.ForeignKey("terminology_systems.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("target_code", sa.String(length=64), nullable=True),
        sa.Column("equivalence", sa.String(length=20), nullable=False, server_default="equivalent"),
        sa.Column("asserted_by", sa.String(length=160), nullable=True),
        sa.Column("source_url", sa.String(length=500), nullable=True),
        sa.Column("effective_date", sa.Date(), nullable=True),
        sa.Column("retired_date", sa.Date(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "source_system_id",
            "source_code",
            "target_system_id",
            "target_code",
            name="uq_terminology_map_pair",
        ),
    )
    op.create_index(
        "ix_terminology_map_source",
        "terminology_concept_maps",
        ["source_system_id", "source_code"],
    )

    _seed_systems()


def _seed_systems() -> None:
    """Register the code systems this platform speaks.

    URIs, publishers and versions are public identifiers — registering them is
    not clinical content. SNOMED CT and LOINC are marked content_is_licensed so
    the service refuses to assert validity for codes it does not hold, rather
    than implying they are fine.
    """
    systems = sa.table(
        "terminology_systems",
        sa.column("uri", sa.String),
        sa.column("name", sa.String),
        sa.column("version", sa.String),
        sa.column("publisher", sa.String),
        sa.column("source_url", sa.String),
        sa.column("content_is_licensed", sa.Boolean),
        sa.column("notes", sa.Text),
    )
    op.bulk_insert(
        systems,
        [
            {
                "uri": "http://snomed.info/sct",
                "name": "SNOMED CT",
                "version": "unloaded",
                "publisher": "SNOMED International",
                "source_url": "http://snomed.info/sct",
                "content_is_licensed": True,
                "notes": (
                    "Registered so bindings can reference it. Content is licensed and is not "
                    "distributed with this repository; validate_code reports that a code cannot "
                    "be verified rather than asserting it is valid."
                ),
            },
            {
                "uri": "http://loinc.org",
                "name": "LOINC",
                "version": "unloaded",
                "publisher": "Regenstrief Institute",
                "source_url": "https://loinc.org",
                "content_is_licensed": True,
                "notes": (
                    "Registered for lab bindings (patient_lab_results.loinc_code). Content "
                    "requires acceptance of the LOINC licence and is not seeded here."
                ),
            },
            {
                "uri": "http://hl7.org/fhir/sid/icd-10",
                "name": "ICD-10",
                "version": "unloaded",
                "publisher": "World Health Organization",
                "source_url": "https://icd.who.int/browse10",
                "content_is_licensed": True,
                "notes": (
                    "Registered for the ICD-10 columns already in use across diagnoses, "
                    "comorbidity rules and education targeting."
                ),
            },
            {
                "uri": "http://unitsofmeasure.org",
                "name": "UCUM",
                "version": "2.1",
                "publisher": "Regenstrief Institute",
                "source_url": "https://ucum.org",
                "content_is_licensed": False,
                "notes": ("Seeded with the units this system already stores for vitals and labs."),
            },
        ],
    )

    conn = op.get_bind()
    ucum_id = conn.execute(
        sa.text("SELECT id FROM terminology_systems WHERE uri = :u AND version = :v"),
        {"u": "http://unitsofmeasure.org", "v": "2.1"},
    ).scalar()

    if ucum_id is None:
        return

    concepts = sa.table(
        "terminology_concepts",
        sa.column("system_id", sa.Integer),
        sa.column("code", sa.String),
        sa.column("display", sa.String),
        sa.column("status", sa.String),
        sa.column("effective_date", sa.Date),
    )
    # Real UCUM codes for units this system already records.
    units = [
        ("mm[Hg]", "millimetre of mercury"),
        ("mg/dL", "milligram per decilitre"),
        ("mmol/L", "millimole per litre"),
        ("%", "percent"),
        ("kg", "kilogram"),
        ("cm", "centimetre"),
        ("Cel", "degree Celsius"),
        ("/min", "per minute"),
        ("kg/m2", "kilogram per square metre"),
    ]
    op.bulk_insert(
        concepts,
        [
            {
                "system_id": ucum_id,
                "code": code,
                "display": display,
                "status": "active",
                "effective_date": date(2026, 1, 1),
            }
            for code, display in units
        ],
    )


def downgrade() -> None:
    op.drop_table("terminology_concept_maps")
    op.drop_table("terminology_value_set_members")
    op.drop_table("terminology_value_sets")
    op.drop_table("terminology_designations")
    op.drop_table("terminology_concepts")
    op.drop_table("terminology_systems")
