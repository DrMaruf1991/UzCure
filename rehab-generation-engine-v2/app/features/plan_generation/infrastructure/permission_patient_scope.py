"""Serialize patient erasure with patient-bound permission operations.

Lock order: patient barrier, dataset barrier, then job/head rows. The maintenance
erasure transaction takes this same patient barrier before changing authority.
"""

import hashlib
from sqlalchemy import text


def patient_barrier_key(patient_id: int) -> int:
    if type(patient_id) is not int or patient_id <= 0:
        raise ValueError("Positive patient identity required")
    digest = hashlib.sha256(f"source-permission-patient:{patient_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def lock_permission_patient(connection, patient_id: int | None) -> None:
    if patient_id is None:
        return
    key = patient_barrier_key(patient_id)
    if connection.dialect.name != "postgresql":
        return
    if connection.execute(text("SHOW transaction_isolation")).scalar_one() != "read committed":
        raise ValueError("Patient permission transactions require READ COMMITTED")
    connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
