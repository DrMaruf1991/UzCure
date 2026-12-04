"""
Cross-Clinic Origin-Read Helper (RLS-safe)
==========================================
The ONLY sanctioned path for a viewing clinic to read an origin clinic's rows.

Why this exists
  RLS isolates by the Postgres GUC ``app.clinic_id`` (SET LOCAL per transaction).
  A request running under viewing-clinic B has app.clinic_id = B, so the origin
  clinic A's rows are filtered out by policy. To read A's record for an AUTHORIZED
  cross-clinic grant, we must run that read with app.clinic_id = A.

Safety contract (MUST be honoured by every caller)
  1. CALL ONLY AFTER the caller has proven an ACTIVE (non-revoked)
     cross_clinic_access grant for (viewing_clinic = caller's clinic,
     origin_patient = the patient) — as ``cross_clinic.get_cross_clinic_history``
     does with its inline grant query. This helper does NOT re-check the grant;
     it assumes the caller already did. (It is a read primitive, not an authZ
     gate.) Note: ``assert_patient_access`` is the SAME-CLINIC ownership guard and
     deliberately does NOT widen for grants — cross-clinic read lives only here.
  2. READ-ONLY. The yielded session is for SELECTs against the origin record.
     Do NOT write through it. Writes belong to the viewing clinic's own session.
  3. ``SET LOCAL`` is transaction-scoped: the override auto-clears at COMMIT/
     ROLLBACK and never leaks across pooled connections (same guarantee the
     per-request RLS listener relies on).
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy.orm import Session

from app.db.database import SessionLocal

logger = logging.getLogger(__name__)


@contextmanager
def origin_clinic_read(origin_clinic_id: int, *, audit_context: str = "") -> Iterator[Session]:
    """Yield a READ-ONLY session whose RLS context is pinned to ``origin_clinic_id``.

    The caller MUST have already verified an active cross_clinic_access grant.

    Usage:
        with origin_clinic_read(origin_clinic_id) as s:
            plan = s.query(RehabPlan).filter(RehabPlan.patient_id == origin_pid).all()
    """
    cid = int(origin_clinic_id)  # injection guard (no bind params on SET LOCAL)
    session = SessionLocal()
    try:
        conn = session.connection()  # opens a transaction
        if conn.dialect.name == "postgresql":
            conn.exec_driver_sql(f"SET LOCAL app.clinic_id = {cid}")
        logger.info(
            "[xclinic] origin read opened: origin_clinic=%s context=%s",
            cid,
            audit_context or "-",
        )
        yield session
    finally:
        try:
            session.rollback()
        finally:
            session.close()


@contextmanager
def trusted_patient_read(*, audit_context: str = "") -> Iterator[Session]:
    """Yield a READ-ONLY session outside tenant AND recipient scoping, for rows about
    ONE patient that belong to several recipients — a patient's unresolved alerts are
    notifications addressed to whichever clinician they were sent to, and the
    recipient policy shows each only to its addressee.

    Same contract as ``origin_clinic_read``: call it only after the caller is
    authorized to read this patient, filter every query by that patient, and
    never write through it. It clears app.clinic_id and app.user_id (the
    permissive policy then allows) and sets app.bypass_rls (the strict policy's
    trusted-session switch), all transaction-local.
    """
    session = SessionLocal()
    try:
        conn = session.connection()  # opens a transaction
        if conn.dialect.name == "postgresql":
            conn.exec_driver_sql("SET LOCAL app.clinic_id = ''")
            conn.exec_driver_sql("SET LOCAL app.user_id = ''")
            conn.exec_driver_sql("SET LOCAL app.bypass_rls = 'on'")
        logger.info("[xclinic] trusted patient read opened: context=%s", audit_context or "-")
        yield session
    finally:
        try:
            session.rollback()
        finally:
            session.close()
