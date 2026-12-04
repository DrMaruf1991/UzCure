"""Terminology answers precisely, or says it does not know.

v7 section 26B asks for terminology as a platform capability. The dangerous
failure modes are not "the feature is missing" — they are a service that
answers confidently when it should not:

  a withdrawn code reported as fine        -> a diagnosis silently changes
                                              meaning across a revision
  a licensed vocabulary reported as valid  -> validity asserted for content the
                                              platform does not hold
  a mapping returned without equivalence   -> "roughly similar" read as "the
                                              same clinical fact"
  a translated label that changes the code -> the label becomes a different
                                              clinical fact

Each has a test.
"""

from __future__ import annotations

import os
from datetime import date
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_terminology.db")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


from app.models.terminology import (
    TerminologyConcept,
    TerminologyConceptMap,
    TerminologyDesignation,
    TerminologySystem,
    TerminologyValueSet,
    TerminologyValueSetMember,
)
from app.services import terminology as service

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)

TEST_TABLES = [
    TerminologySystem.__table__,
    TerminologyConcept.__table__,
    TerminologyDesignation.__table__,
    TerminologyValueSet.__table__,
    TerminologyValueSetMember.__table__,
    TerminologyConceptMap.__table__,
]

LOCAL = "http://uzcure.com/fhir/CodeSystem/local-diagnosis"
ICD10 = "http://hl7.org/fhir/sid/icd-10"
SNOMED = "http://snomed.info/sct"


def setup_function():
    drop_tables(engine, TEST_TABLES)
    create_tables(engine, TEST_TABLES)


def _system(db, uri, name, version="1.0", licensed=False):
    row = TerminologySystem(
        uri=uri, name=name, version=version, is_active=True, content_is_licensed=licensed
    )
    db.add(row)
    db.flush()
    return row


def _concept(db, system, code, display, status="active", **kw):
    row = TerminologyConcept(system_id=system.id, code=code, display=display, status=status, **kw)
    db.add(row)
    db.flush()
    return row


def _seed():
    db = TestingSessionLocal()
    icd = _system(db, ICD10, "ICD-10", "2019")
    local = _system(db, LOCAL, "Local diagnosis terms", "1.0")
    _concept(db, icd, "I63.9", "Cerebral infarction, unspecified")
    _concept(
        db,
        icd,
        "I64",
        "Stroke, not specified as haemorrhage or infarction",
        status="deprecated",
        replaced_by_code="I63.9",
        retired_date=date(2020, 1, 1),
    )
    db.commit()
    return db, icd, local


# ── a withdrawn code must not read as fine ───────────────────────────────


def test_an_active_code_is_valid_and_usable():
    db, _icd, _local = _seed()
    try:
        r = service.validate_code(db, system_uri=ICD10, code="I63.9")
        assert r.valid is True
        assert r.usable is True
        assert r.status == "active"
        assert r.system_version == "2019"
    finally:
        db.close()


def test_a_deprecated_code_stays_valid_but_is_not_usable():
    """History must keep resolving; new coding must not spread a withdrawn code."""
    db, _icd, _local = _seed()
    try:
        r = service.validate_code(db, system_uri=ICD10, code="I64")
        assert r.valid is True, "a historical record containing this code must still resolve"
        assert r.usable is False, "a withdrawn code must not be offered for new coding"
        assert r.status == "deprecated"
        assert r.replaced_by_code == "I63.9", "the caller needs to know what replaces it"
    finally:
        db.close()


def test_an_unknown_code_is_unknown_not_probably_fine():
    db, _icd, _local = _seed()
    try:
        r = service.validate_code(db, system_uri=ICD10, code="ZZ99.9")
        assert r.valid is False
        assert r.usable is False
        assert r.status is None
    finally:
        db.close()


def test_a_licensed_vocabulary_is_never_asserted_valid():
    """Being honest about not knowing is the correct answer.

    SNOMED content is not distributed here. Reporting a code as valid because
    the vocabulary is absent would assert clinical identity the platform cannot
    stand behind.
    """
    db, _icd, _local = _seed()
    try:
        _system(db, SNOMED, "SNOMED CT", "unloaded", licensed=True)
        db.commit()
        r = service.validate_code(db, system_uri=SNOMED, code="22298006")
        assert r.valid is False
        assert r.usable is False
        assert "licensed" in r.message.lower() or "cannot be verified" in r.message.lower()
    finally:
        db.close()


def test_an_unregistered_system_is_reported_as_such():
    db, _icd, _local = _seed()
    try:
        r = service.validate_code(db, system_uri="http://example.com/nope", code="x")
        assert r.valid is False
        assert "not registered" in r.message
    finally:
        db.close()


# ── language changes display, never meaning ──────────────────────────────


def test_a_designation_changes_the_label_not_the_code():
    """The core rule: 'multilingual display terms without changing coded meaning'."""
    db, icd, _local = _seed()
    try:
        concept = db.query(TerminologyConcept).filter(TerminologyConcept.code == "I63.9").first()
        db.add(
            TerminologyDesignation(
                concept_id=concept.id, language="ru", display="Инфаркт мозга неуточнённый"
            )
        )
        db.commit()

        ru = service.lookup(db, system_uri=ICD10, code="I63.9", language="ru")
        en = service.lookup(db, system_uri=ICD10, code="I63.9", language="en")

        assert ru["code"] == en["code"] == "I63.9", "language must never change the code"
        assert ru["display"] == en["display"], "the canonical meaning is language-independent"
        assert ru["display_localized"] == "Инфаркт мозга неуточнённый"
        assert ru["display_language"] == "ru"
    finally:
        db.close()


def test_a_missing_designation_falls_back_to_canonical_not_blank():
    db, _icd, _local = _seed()
    try:
        result = service.lookup(db, system_uri=ICD10, code="I63.9", language="uz-Cyrl")
        assert result["display_localized"] == "Cerebral infarction, unspecified"
        assert result["display_language"] is None
    finally:
        db.close()


# ── a mapping without equivalence is not a mapping ───────────────────────


def test_translate_states_how_close_the_match_is():
    db, icd, local = _seed()
    try:
        db.add(
            TerminologyConceptMap(
                source_system_id=local.id,
                source_code="гонартроз",
                target_system_id=icd.id,
                target_code="M17.0",
                equivalence="wider",
                asserted_by="clinical terminology group",
            )
        )
        db.commit()
        r = service.translate(db, source_uri=LOCAL, code="гонартроз", target_uri=ICD10)
        assert r["matched"] is True
        assert r["matches"][0]["code"] == "M17.0"
        assert r["matches"][0]["equivalence"] == "wider", (
            "a caller must be able to tell an exact match from a broader one"
        )
    finally:
        db.close()


def test_no_governed_mapping_returns_no_guess():
    db, _icd, _local = _seed()
    try:
        r = service.translate(db, source_uri=LOCAL, code="unmapped term", target_uri=ICD10)
        assert r["matched"] is False
        assert r["matches"] == []
        assert "do not infer" in r["message"]
    finally:
        db.close()


def test_an_explicitly_unmatched_mapping_is_distinguishable_from_silence():
    """'Someone looked and found no safe mapping' is stronger than 'nothing here'."""
    db, icd, local = _seed()
    try:
        db.add(
            TerminologyConceptMap(
                source_system_id=local.id,
                source_code="ambiguous local term",
                target_system_id=icd.id,
                target_code=None,
                equivalence="unmatched",
                comment="No ICD-10 concept covers this without loss of meaning.",
            )
        )
        db.commit()
        r = service.translate(db, source_uri=LOCAL, code="ambiguous local term", target_uri=ICD10)
        assert r["matched"] is False
        assert "no safe mapping" in r["message"]
    finally:
        db.close()


def test_a_retired_mapping_is_not_returned():
    db, icd, local = _seed()
    try:
        db.add(
            TerminologyConceptMap(
                source_system_id=local.id,
                source_code="old term",
                target_system_id=icd.id,
                target_code="I64",
                equivalence="equivalent",
                retired_date=date(2020, 1, 1),
            )
        )
        db.commit()
        r = service.translate(db, source_uri=LOCAL, code="old term", target_uri=ICD10)
        assert r["matched"] is False, "a retired mapping must not keep being applied"
    finally:
        db.close()


# ── value sets and withdrawal detection ──────────────────────────────────


def test_expand_returns_the_members():
    db, icd, _local = _seed()
    try:
        vs = TerminologyValueSet(
            uri="http://uzcure.com/fhir/ValueSet/stroke-diagnoses",
            name="Stroke diagnoses",
            version="1.0",
        )
        db.add(vs)
        db.flush()
        concept = db.query(TerminologyConcept).filter(TerminologyConcept.code == "I63.9").first()
        db.add(TerminologyValueSetMember(value_set_id=vs.id, concept_id=concept.id))
        db.commit()

        result = service.expand(
            db, value_set_uri="http://uzcure.com/fhir/ValueSet/stroke-diagnoses"
        )
        assert result["total"] == 1
        assert result["concepts"][0]["code"] == "I63.9"
    finally:
        db.close()


def test_deprecated_in_use_finds_withdrawn_stored_codes():
    """The detection v7 asks for: which codes already in our tables are stale."""
    db, _icd, _local = _seed()
    try:
        found = service.deprecated_in_use(db, system_uri=ICD10, codes=["I63.9", "I64", "ZZ99"])
        codes = {f["code"] for f in found}
        assert codes == {"I64"}, f"expected only the withdrawn code, got {codes}"
        assert found[0]["replaced_by_code"] == "I63.9"
    finally:
        db.close()


def test_validate_requires_both_arguments():
    db, _icd, _local = _seed()
    try:
        with pytest.raises(service.TerminologyError):
            service.validate_code(db, system_uri=ICD10, code="")
    finally:
        db.close()
