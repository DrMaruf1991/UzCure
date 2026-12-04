"""Governed terminology — v7 section 26B.

    "Terminology must be a platform capability, NOT CODES SCATTERED ACROSS
     TABLES. Provide governed terminology services for: code validation and
     lookup; value-set expansion; version management; deprecated/inactive code
     detection; ConceptMap-based translation/mapping; local/hospital terminology
     <-> international terminology mappings; multilingual display terms WITHOUT
     CHANGING UNDERLYING CODED MEANING; terminology provenance and effective
     dates."

WHY THIS EXISTS

Codes were spread across at least ten tables with no governance:

    patient_lab_results.loinc_code          baseline_assessments.diagnosis_icd10
    comorbidity_synergy_rules.condition_*   education_entries.conditions_icd10
    exercise_cache.icd11_codes              diagnosis_local_aliases.icd10_code
    icd10_keyword_map.icd10_code            ...

Nothing validated any of them, nothing knew which ICD-10 revision a stored code
belonged to, and nothing could tell an active code from one withdrawn two
revisions ago. A stored code that no longer exists reads exactly like a valid
one.

THE RULE THIS SCHEMA ENFORCES

A designation carries LANGUAGE, never meaning. `TerminologyConcept.code` and
`.display` are the canonical identity; `TerminologyDesignation` adds "how this
concept is written in Russian" and can never change which concept it is. That
separation is the whole point of v7's phrase "without changing underlying coded
meaning" — a translated label must not become a different clinical fact.

WHAT IS NOT HERE

No SNOMED CT or LOINC content. Those are licensed vocabularies with real
distribution terms, and inventing plausible-looking codes to make a table
non-empty would put fabricated clinical identity into the record. The schema
holds them; loading them is a licensing and curation decision.
"""

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from app.db.database import Base

# A concept's lifecycle. `deprecated` still resolves — historical records must
# stay readable — but must not be offered for new coding.
CONCEPT_ACTIVE = "active"
CONCEPT_DEPRECATED = "deprecated"
CONCEPT_RETIRED = "retired"
CONCEPT_STATUSES = (CONCEPT_ACTIVE, CONCEPT_DEPRECATED, CONCEPT_RETIRED)

# FHIR ConceptMap equivalence, kept to the values that carry a clinical
# difference. `unmatched` is deliberately available: recording that no safe
# mapping exists is a real answer, and better than forcing an approximate one.
EQUIV_EQUIVALENT = "equivalent"
EQUIV_WIDER = "wider"
EQUIV_NARROWER = "narrower"
EQUIV_INEXACT = "inexact"
EQUIV_UNMATCHED = "unmatched"
EQUIVALENCES = (EQUIV_EQUIVALENT, EQUIV_WIDER, EQUIV_NARROWER, EQUIV_INEXACT, EQUIV_UNMATCHED)


class TerminologySystem(Base):
    """A code system at a specific version, with where it came from."""

    __tablename__ = "terminology_systems"
    __table_args__ = (UniqueConstraint("uri", "version", name="uq_terminology_system_uri_version"),)

    id = Column(Integer, primary_key=True)
    # Canonical identifier, e.g. "http://snomed.info/sct", "http://loinc.org",
    # "http://hl7.org/fhir/sid/icd-10", "http://unitsofmeasure.org".
    uri = Column(String(255), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    version = Column(String(80), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True, index=True)

    # Provenance and effective dating — v7 requires both.
    publisher = Column(String(160), nullable=True)
    source_url = Column(String(500), nullable=True)
    effective_date = Column(Date, nullable=True)
    retired_date = Column(Date, nullable=True)
    # True when the content is licensed and therefore not distributed here.
    content_is_licensed = Column(Boolean, nullable=False, default=False)
    notes = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class TerminologyConcept(Base):
    """One code within a system. `display` is the canonical meaning."""

    __tablename__ = "terminology_concepts"
    __table_args__ = (
        UniqueConstraint("system_id", "code", name="uq_terminology_concept_system_code"),
        Index("ix_terminology_concept_status", "system_id", "status"),
    )

    id = Column(Integer, primary_key=True)
    system_id = Column(
        Integer,
        ForeignKey("terminology_systems.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    code = Column(String(64), nullable=False, index=True)
    display = Column(String(500), nullable=False)
    status = Column(String(20), nullable=False, default=CONCEPT_ACTIVE, index=True)

    effective_date = Column(Date, nullable=True)
    retired_date = Column(Date, nullable=True)
    # What replaces it, when a code is withdrawn in favour of another.
    replaced_by_code = Column(String(64), nullable=True)
    properties = Column(JSON, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class TerminologyDesignation(Base):
    """How a concept is written in one language.

    A designation NEVER changes which concept this is. It carries language, not
    meaning — the distinction v7 draws when it asks for "multilingual display
    terms without changing underlying coded meaning".
    """

    __tablename__ = "terminology_designations"
    __table_args__ = (
        UniqueConstraint(
            "concept_id", "language", "use", name="uq_terminology_designation_concept_lang_use"
        ),
    )

    id = Column(Integer, primary_key=True)
    concept_id = Column(
        Integer,
        ForeignKey("terminology_concepts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    language = Column(String(16), nullable=False, index=True)  # en, uz, ru, uz-Cyrl
    display = Column(String(500), nullable=False)
    # "preferred" | "synonym" | "local" — a hospital's own wording is a `local`
    # designation, not a different concept.
    use = Column(String(24), nullable=False, default="preferred")

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class TerminologyValueSet(Base):
    """A named, versioned set of concepts — the unit a form or rule binds to."""

    __tablename__ = "terminology_value_sets"
    __table_args__ = (
        UniqueConstraint("uri", "version", name="uq_terminology_valueset_uri_version"),
    )

    id = Column(Integer, primary_key=True)
    uri = Column(String(255), nullable=False, index=True)
    name = Column(String(160), nullable=False)
    version = Column(String(80), nullable=False)
    description = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    effective_date = Column(Date, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class TerminologyValueSetMember(Base):
    __tablename__ = "terminology_value_set_members"
    __table_args__ = (
        UniqueConstraint("value_set_id", "concept_id", name="uq_terminology_vs_member"),
    )

    id = Column(Integer, primary_key=True)
    value_set_id = Column(
        Integer,
        ForeignKey("terminology_value_sets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    concept_id = Column(
        Integer,
        ForeignKey("terminology_concepts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


class TerminologyConceptMap(Base):
    """A governed mapping between two systems.

    This is where local hospital vocabulary meets international terminology —
    v7's "local/hospital terminology <-> international terminology mappings".
    `equivalence` is mandatory because a mapping without it is a claim of
    sameness that may not be true; `unmatched` is a legitimate, recordable
    answer.
    """

    __tablename__ = "terminology_concept_maps"
    __table_args__ = (
        UniqueConstraint(
            "source_system_id",
            "source_code",
            "target_system_id",
            "target_code",
            name="uq_terminology_map_pair",
        ),
        Index("ix_terminology_map_source", "source_system_id", "source_code"),
    )

    id = Column(Integer, primary_key=True)
    source_system_id = Column(
        Integer, ForeignKey("terminology_systems.id", ondelete="CASCADE"), nullable=False
    )
    source_code = Column(String(64), nullable=False)
    target_system_id = Column(
        Integer, ForeignKey("terminology_systems.id", ondelete="CASCADE"), nullable=False
    )
    target_code = Column(String(64), nullable=True)  # null when unmatched
    equivalence = Column(String(20), nullable=False, default=EQUIV_EQUIVALENT)

    # Who asserted this mapping, and when it applies from.
    asserted_by = Column(String(160), nullable=True)
    source_url = Column(String(500), nullable=True)
    effective_date = Column(Date, nullable=True)
    retired_date = Column(Date, nullable=True)
    comment = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
