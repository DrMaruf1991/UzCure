"""Make the system state which PHI columns are encrypted at rest.

WHY THIS EXISTS
---------------
`nurse_visits` stored a patient's NAME, HOME ADDRESS, GPS COORDINATES, clinical
NOTES and VITALS in plaintext, while 55 columns elsewhere in the same codebase
are Fernet-encrypted (`patients.diagnosis`, `users.encrypted_full_name`,
`patient_allergies.allergen`). Nothing reported the inconsistency. It was found
by a human reading model files — which is luck, not testing, and does not scale
to the next table someone adds.

So the condition is now computed from the ORM metadata on every `/health`: for
every column whose NAME matches the PHI vocabulary below, is its type an
`Encrypted*` decorator?

DELIBERATELY NAME-BASED, WITH AN EXPLICIT ALLOWLIST
---------------------------------------------------
There is no machine-readable "this is PHI" marker on the columns, so the only
signal available is the name. That over-matches — `clinic.address` is not
patient data, `exercise_library.notes` is clinical content but not personal.
Every such case must be listed in `REVIEWED_PLAINTEXT` with a reason, which
turns "we never looked" into "someone decided". An unreviewed match is what
`/health` reports.

This is a REPORTING signal, not enforcement. Encryption is enforced by the
column type; this catches the column that never got one.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# Column-name fragments that indicate personal or clinical data about a person.
PHI_NAME_PARTS: tuple[str, ...] = (
    "full_name",
    "patient_name",
    "address",
    "phone",
    "birth_date",
    "date_of_birth",
    "dob",
    "diagnosis",
    "diagnoses",
    "allergen",
    "latitude",
    "longitude",
    "vitals",
    "passport",
    "national_id",
)

# Matches of the vocabulary above that are NOT patient PHI, each with the reason
# it is exempt. Anything not listed here and not encrypted is reported.
REVIEWED_PLAINTEXT: dict[str, str] = {
    # Organisation data, not a person's.
    "clinics.address": "clinic premises, not patient data",
    "clinics.phone": "clinic switchboard, publicly listed",
    "clinic_branches.address": "branch premises",
    "clinic_branches.phone": "branch switchboard",
    # Lookup/reference content that describes an exercise, not a patient.
    "exercise_library.notes": "catalogue content, identical for every patient",
    # Hashes are one-way and exist precisely so the plaintext is not stored.
    "users.full_name_hash": "one-way hash, not recoverable",
    "users.phone_hash": "one-way hash, used for lookup",
    # Not a person: a medical society, published publicly.
    "evidence_societies.full_name": "organisation name, public reference data",
    # Security telemetry. An IP is needed IN THE CLEAR to investigate abuse and
    # is already retention-bounded; encrypting it would defeat the audit trail.
    "audit_logs.ip_address": "security audit trail, must stay queryable",
    "user_sessions.ip_address": "session security telemetry",
    "baseline_assessments.diagnosis_date": (
        "structured date required for clinical ordering; no diagnosis or identity by itself"
    ),
}


# Suffixes that make a PHI-vocabulary match a NON-secret by construction.
# `phone_hash` is one-way; `phone_verified` is a boolean flag. Matching on the
# name alone flagged both, which is the cost of a name-based signal — handled
# structurally here rather than by listing every table.
NON_SECRET_SUFFIXES: tuple[str, ...] = ("_hash", "_verified", "_at", "_count", "_id")


def _is_encrypted(col: Any) -> bool:
    t = type(col.type).__name__
    return t.startswith("Encrypted")


def _audit_metadata(metadata: Any) -> dict[str, Any]:
    """Audit supplied SQLAlchemy metadata; separated so the detector can go red in tests."""
    checked = 0
    encrypted = 0
    plaintext: list[str] = []
    for table in metadata.tables.values():
        for col in table.columns:
            name = col.name.lower()
            if not any(part in name for part in PHI_NAME_PARTS):
                continue
            if name.endswith(NON_SECRET_SUFFIXES):
                continue
            if type(col.type).__name__ == "Boolean":
                continue
            key = f"{table.name}.{col.name}"
            if key in REVIEWED_PLAINTEXT:
                continue
            checked += 1
            if _is_encrypted(col):
                encrypted += 1
            else:
                plaintext.append(key)
    return {
        "checked": checked,
        "encrypted": encrypted,
        "plaintext": sorted(plaintext),
        "reviewed_exemptions": len(REVIEWED_PLAINTEXT),
        "ok": not plaintext,
    }


def audit() -> dict[str, Any]:
    """Walk the ORM metadata and report unencrypted PHI-looking columns."""
    try:
        import app.models  # noqa: F401 — registers every model
        from app.db.database import Base

        return _audit_metadata(Base.metadata)
    except Exception:  # pragma: no cover — never fail a health probe
        logger.exception("phi_at_rest_audit_failed")
        return {"ok": None, "error": "unavailable"}
