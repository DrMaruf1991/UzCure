"""Seed the canonical end-to-end TEST accounts (one per role) + their data graph.

Why this exists
---------------
The product owner needs a fixed, always-present set of credentials to exercise
every role's flow on the live deployment. Without a deterministic seed these
rows get wiped on every fresh database / redeploy and the accounts "disappear".
This seeder recreates them **idempotently on every deploy** so the same logins
always work end-to-end.

Which roles are seeded is decided entirely by which passwords are configured:
a role is created when ``_password_for`` resolves a password for it, and
skipped when it does not. There is no second opt-out list to drift out of
sync with reality.

It is intentionally idempotent: it upserts by the same natural keys the app
uses (``phone_hash`` for users, unique membership/enrolment keys for the
relational rows) and **resets the passwords to the known values on every run**,
so a manual password change or a partial row never leaves an account unusable.

The accounts and the relational graph each role needs to actually work
(mirrors ``app/api/deps/patient_access.py``):

  * doctor       — Doctor profile (verified) + clinic membership + an active
                   DoctorPatient assignment to the test patient.
  * clinic_admin — clinic membership (sees any patient in the clinic).
  * nurse        — an assigned NurseVisit for the test patient (visit-scoped).
  * patient      — a Patient enrolment in the clinic.
  * caregiver    — an active CaregiverLink to the test patient.
  * admin        — platform super-admin (unrestricted; no extra rows needed).
                   NOT seeded by default: ``admin`` is in
                   ``NO_SHARED_PASSWORD_ROLES``, so it ignores the shared
                   password entirely and appears only when someone sets
                   ``SEED_TEST_USER_PASSWORD_ADMIN`` on purpose. A known-password
                   super-admin on a live API is the one account worth an
                   explicit, separate decision.

Security
--------
These are KNOWN-PASSWORD accounts (including a platform admin). That is a
deliberate, owner-requested testing affordance, but it is a risk for a public
launch. The seeder is gated by the ``SEED_TEST_USERS`` env var:

    SEED_TEST_USERS=true/1/yes/on → accounts are (re)created on deploy.
    anything else, incl. unset     → seeder no-ops.

Under ``ENVIRONMENT=production`` the var is required and fail-closed: unset or
blank does NOT seed. See ``_enabled``. A healthy container therefore proves
nothing about whether seeding ran — check the logs or try a login.

The function never raises: a failure here must not break the deploy (start.sh
treats a seed exception as fatal). It logs and returns instead.
"""

from __future__ import annotations

import logging
import os
from datetime import date, datetime, timedelta, timezone

from app.core.encryption import hash_field
from app.core.security import get_password_hash
from app.db.database import SessionLocal

logger = logging.getLogger(__name__)


# (label, phone, role) — the PASSWORD IS NOT STORED HERE.
#
# It used to be, as six string literals. Those literals were real, working
# credentials for accounts that exist on the live API (including a platform
# admin), committed to the repository and therefore present in every clone and
# in Git history. A password in source control is disclosed to everyone who has
# ever had read access, and cannot be un-disclosed by editing the file.
#
# The password now comes from SEED_TEST_USER_PASSWORD at run time. There is no
# fallback and no default: if the seeder is enabled without it, seeding is
# SKIPPED and logged loudly. A weak default would simply move the problem, and a
# generated one would create accounts nobody can sign into.
TEST_USERS = [
    ("Test Doctor", "+998901234567", "doctor"),
    ("Test Clinic Admin", "+998901234501", "clinic_admin"),
    ("Test Patronage Nurse", "+998901234503", "nurse"),
    ("Test Patient", "+998901234502", "patient"),
    ("Test Caregiver", "+998901234504", "caregiver"),
    ("Test General Practitioner", "+998901234505", "gp"),
    ("Test System Admin", "+998901234506", "admin"),
]

SEED_PASSWORD_ENV = "SEED_TEST_USER_PASSWORD"
GP_DEMO_ENABLED_ENV = "SEED_GP_WORKSPACE_DEMO"
GP_DEMO_PASSWORD_ENV = "SEED_GP_WORKSPACE_DEMO_PASSWORD"
GP_TEST_USER = ("Test General Practitioner", "+998901234505", "gp")


def _seed_password() -> str | None:
    """The shared password for the seeded QA accounts, from the environment.

    Returns None when unset or blank, which callers must treat as "do not seed".
    """
    return (os.environ.get(SEED_PASSWORD_ENV) or "").strip() or None


# Roles that must never inherit the shared password. `admin` is a platform
# super-admin: seeding it is a deliberate, separately-authorised act, not
# something that follows from setting one convenience variable for the QA
# accounts. It seeds only when SEED_TEST_USER_PASSWORD_ADMIN is set explicitly.
NO_SHARED_PASSWORD_ROLES = frozenset({"admin"})


def _role_password_env(role: str) -> str:
    """The per-role override variable name, e.g. clinic_admin -> ..._CLINIC_ADMIN."""
    return f"{SEED_PASSWORD_ENV}_{role.upper()}"


def _password_for(role: str) -> str | None:
    """Resolve one role's password: per-role variable first, shared as fallback.

    Returning None means "do not seed this role" — that is the whole exclusion
    mechanism. There is no separate opt-out list to keep in sync: a role is
    seeded exactly when a password for it can be resolved, so an operator who
    supplies four passwords gets four accounts and nothing else.

    Roles in NO_SHARED_PASSWORD_ROLES ignore the shared fallback entirely.
    """
    explicit = (os.environ.get(_role_password_env(role)) or "").strip()
    if explicit:
        return explicit
    if role in NO_SHARED_PASSWORD_ROLES:
        return None
    return _seed_password()


def _enabled() -> bool:
    """Known-password test accounts. FAIL-CLOSED in production.

    - Non-production: default ON (dev convenience); explicit false/0/no/off disables.
    - ENVIRONMENT=production: requires EXPLICIT opt-in (SEED_TEST_USERS in
      {true,1,yes,on}). A missing/blank var NO LONGER seeds. This is the hardening
      for the finding that these fixed-phone, known-password accounts (incl. a
      platform admin) were confirmed loginable on the live prod API: previously the
      var defaulted ON, so losing SEED_TEST_USERS=false in production would silently
      re-create them on the next deploy. Fail-closed removes that footgun. (It does
      NOT retire accounts already seeded — that is a separate operator action:
      disable/rotate the existing rows.)
    """
    from app.core.deployment_class import deployment_class, real_deployment

    raw = (os.environ.get("SEED_TEST_USERS") or "").strip().lower()
    # S1: decided by the declared class, never the ENVIRONMENT label. Production
    # (and an undeclared class, fail closed) never seeds known-password accounts;
    # staging seeds them only on the explicit opt-in; local/test default on.
    if deployment_class() in (None, "production"):
        return False
    if real_deployment():
        return raw in {"true", "1", "yes", "on"}
    return (raw or "true") not in {"false", "0", "no", "off", ""}


def _gp_demo_enabled() -> bool:
    """A GP-only production demonstration requires a separate explicit opt-in."""
    return (os.environ.get(GP_DEMO_ENABLED_ENV) or "").strip().lower() in {
        "true",
        "1",
        "yes",
        "on",
    }


def _upsert_user(db, label: str, phone: str, password: str, role: str):
    """Create or update a user by phone_hash; always reset the known password."""
    from app.models.user import User

    user = db.query(User).filter(User.phone_hash == hash_field(phone)).first()
    if user is None:
        user = User(
            phone=phone,
            full_name=label,
            role=role,
            hashed_password=get_password_hash(password),
            is_active=True,
            phone_verified=True,
        )
        db.add(user)
    else:
        user.full_name = label
        user.role = role
        user.hashed_password = get_password_hash(password)
        user.is_active = True
        user.phone_verified = True
    db.flush()
    return user


def _get_or_create_default_clinic(db):
    from app.models.clinic import Clinic

    clinic = db.query(Clinic).filter(Clinic.slug == "default").first()
    if clinic is None:
        clinic = Clinic(name="Default Clinic", slug="default", country="UZ")
        db.add(clinic)
        db.flush()
    return clinic


def _ensure_membership(db, user_id: int, clinic_id: int, *, primary: bool) -> None:
    from app.models.doctor_clinic_membership import DoctorClinicMembership

    m = (
        db.query(DoctorClinicMembership)
        .filter(
            DoctorClinicMembership.doctor_user_id == user_id,
            DoctorClinicMembership.clinic_id == clinic_id,
        )
        .first()
    )
    if m is None:
        db.add(
            DoctorClinicMembership(
                doctor_user_id=user_id,
                clinic_id=clinic_id,
                status="active",
                is_primary_membership=primary,
            )
        )
    else:
        m.status = "active"
    db.flush()


def _ensure_doctor_profile(db, user_id: int) -> None:
    from app.models.doctor import Doctor

    doc = db.query(Doctor).filter(Doctor.user_id == user_id).first()
    if doc is None:
        db.add(Doctor(user_id=user_id, is_verified=True, is_public_profile=True))
    else:
        doc.is_verified = True
    db.flush()


def _ensure_patient(db, user_id: int, clinic_id: int):
    from app.models.patient import Patient

    patient = (
        db.query(Patient).filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id).first()
    )
    if patient is None:
        patient = Patient(
            user_id=user_id,
            clinic_id=clinic_id,
            enrollment_status="active",
        )
        db.add(patient)
        db.flush()
    else:
        patient.enrollment_status = "active"
        db.flush()
    return patient


def _ensure_doctor_patient(db, doctor_user_id: int, patient_id: int, clinic_id: int) -> None:
    from app.models.doctor_patient import DoctorPatient

    link = (
        db.query(DoctorPatient)
        .filter(
            DoctorPatient.doctor_id == doctor_user_id,
            DoctorPatient.patient_id == patient_id,
            DoctorPatient.clinic_id == clinic_id,
        )
        .first()
    )
    if link is None:
        db.add(
            DoctorPatient(
                doctor_id=doctor_user_id,
                patient_id=patient_id,
                clinic_id=clinic_id,
                role="primary",
                status="active",
            )
        )
    elif link.episode_ended_at is not None:
        # A CLOSED EPISODE IS HISTORY, NOT A ROW TO FLIP BACK. The DB invariant
        # ck_doctor_patient_active_episode_open refuses status='active' on a row
        # whose episode has ended, and this seed tripped it on every boot once
        # the test patient had been soft-deleted (ended_reason
        # patient_soft_deleted): the IntegrityError rolled back the whole
        # account graph, so no test account was ensured at all. Reopening an
        # episode is a clinical assignment decision made through
        # /doctor-patient/assign; a convenience seed states the fact and moves on.
        logger.info(
            "  [test_users] doctor_patient link %s is closed (status=%s, ended_reason=%s); "
            "not reactivated — assign the test patient through the product if needed.",
            link.id,
            link.status,
            link.ended_reason,
        )
    else:
        link.status = "active"
    db.flush()


def _ensure_caregiver_link(db, caregiver_user_id: int, patient_id: int, name: str) -> None:
    from app.models.caregiver import CaregiverLink

    link = (
        db.query(CaregiverLink)
        .filter(
            CaregiverLink.caregiver_user_id == caregiver_user_id,
            CaregiverLink.patient_id == patient_id,
        )
        .first()
    )
    if link is None:
        db.add(
            CaregiverLink(
                caregiver_user_id=caregiver_user_id,
                patient_id=patient_id,
                caregiver_name=name,
                relation_type="family",
                is_active=True,
                # The seeded caregiver is a working relationship. Without an
                # acceptance the link grants nothing (granted_caregiver_link_filter)
                # and the patient's Family access screen rightly shows "pending".
                accepted_at=datetime.now(timezone.utc),
            )
        )
    else:
        link.is_active = True
        if link.accepted_at is None:
            link.accepted_at = datetime.now(timezone.utc)
    db.flush()


def _ensure_nurse_visit(db, nurse_user_id: int, patient_id: int, patient_name: str) -> None:
    from app.models.nurse_visit import NurseVisit

    visit = (
        db.query(NurseVisit)
        .filter(
            NurseVisit.assigned_nurse_user_id == nurse_user_id,
            NurseVisit.patient_id == patient_id,
        )
        .first()
    )
    if visit is None:
        db.add(
            NurseVisit(
                patient_id=patient_id,
                patient_name=patient_name,
                patient_address="Test address, Tashkent",
                visit_type="patronage",
                scheduled_date=date.today() + timedelta(days=1),
                scheduled_time="10:00",
                status="scheduled",
                assigned_nurse="Test Patronage Nurse",
                assigned_nurse_user_id=nurse_user_id,
            )
        )
        db.flush()


def _ensure_gp_territorial_access(
    db, *, gp_user_id: int, nurse_user_id: int, patient_id: int
) -> None:
    """Seed a real territorial authorisation graph for the test patient only."""
    from app.models.territory import (
        CareOrganization,
        CareOrganizationMember,
        TerritorialAssignment,
        Territory,
        TerritoryLevel,
    )

    level = db.query(TerritoryLevel).filter(TerritoryLevel.code == "test_demo").first()
    if level is None:
        level = TerritoryLevel(
            code="test_demo",
            label="Demonstration catchment",
            depth=99,
            is_reportable=False,
        )
        db.add(level)
        db.flush()

    territory = db.query(Territory).filter(Territory.code == "test_demo_territory").first()
    if territory is None:
        territory = Territory(
            code="test_demo_territory",
            name="Demonstration territory",
            level_id=level.id,
            settlement_type="rural",
            is_active=True,
        )
        db.add(territory)
        db.flush()

    organization = (
        db.query(CareOrganization)
        .filter(CareOrganization.code == "test_demo_family_practice")
        .first()
    )
    if organization is None:
        organization = CareOrganization(
            code="test_demo_family_practice",
            name="Demonstration family practice",
            territory_id=territory.id,
            org_type="family_practice",
            is_active=True,
        )
        db.add(organization)
        db.flush()

    for user_id, member_role in ((gp_user_id, "gp"), (nurse_user_id, "patronage_nurse")):
        member = (
            db.query(CareOrganizationMember)
            .filter(
                CareOrganizationMember.organization_id == organization.id,
                CareOrganizationMember.user_id == user_id,
                CareOrganizationMember.member_role == member_role,
            )
            .first()
        )
        if member is None:
            db.add(
                CareOrganizationMember(
                    organization_id=organization.id,
                    user_id=user_id,
                    member_role=member_role,
                    is_active=True,
                )
            )
        else:
            member.is_active = True
            member.effective_to = None
    db.flush()

    assignment = (
        db.query(TerritorialAssignment)
        .filter(
            TerritorialAssignment.patient_id == patient_id,
            TerritorialAssignment.status == "active",
        )
        .first()
    )
    if assignment is None:
        db.add(
            TerritorialAssignment(
                patient_id=patient_id,
                territory_id=territory.id,
                organization_id=organization.id,
                gp_user_id=gp_user_id,
                nurse_user_id=nurse_user_id,
                handover_state="treatment_center",
                status="active",
                resolved_by="imported",
            )
        )
    else:
        assignment.territory_id = territory.id
        assignment.organization_id = organization.id
        assignment.gp_user_id = gp_user_id
        assignment.nurse_user_id = nurse_user_id
        assignment.handover_state = "treatment_center"
        assignment.resolved_by = "imported"
    db.flush()


def seed_gp_workspace_demo() -> None:
    """Provision only the GP workspace demo without resetting the six existing users.

    The feature is used for expert demonstrations against the production backend.
    It is deliberately opt-in and requires its own non-source-controlled password.
    """
    if not _gp_demo_enabled():
        return

    password = (os.environ.get(GP_DEMO_PASSWORD_ENV) or "").strip()
    if not password:
        logger.error("[gp_workspace_demo] enabled but %s is unset; skipping.", GP_DEMO_PASSWORD_ENV)
        return

    from app.models.patient import Patient
    from app.models.user import User

    db = SessionLocal()
    try:
        patient_user = db.query(User).filter(User.phone_hash == hash_field("+998901234502")).first()
        nurse_user = db.query(User).filter(User.phone_hash == hash_field("+998901234503")).first()
        if patient_user is None or nurse_user is None:
            logger.error(
                "[gp_workspace_demo] prerequisite test patient or nurse is unavailable; skipping."
            )
            return

        patient = db.query(Patient).filter(Patient.user_id == patient_user.id).first()
        if patient is None or nurse_user.role != "nurse":
            logger.error("[gp_workspace_demo] prerequisite test graph is invalid; skipping.")
            return

        label, phone, role = GP_TEST_USER
        gp_user = _upsert_user(db, label, phone, password, role)
        _ensure_gp_territorial_access(
            db,
            gp_user_id=gp_user.id,
            nurse_user_id=nurse_user.id,
            patient_id=patient.id,
        )
        db.commit()
        logger.info(
            "[gp_workspace_demo] ensured production GP demonstration account and territory graph."
        )
    except Exception as exc:  # the production start sequence must remain available
        db.rollback()
        logger.error("[gp_workspace_demo] seed failed (non-fatal): %s", exc)
    finally:
        db.close()


def seed() -> None:
    """Idempotently (re)create the seven test accounts and their data graph."""
    if not _enabled():
        logger.info("  [test_users] SEED_TEST_USERS disabled — skipping.")
        return

    # Each role is seeded only if a password resolves for it, so the operator
    # chooses the set by choosing which variables to supply.
    passwords = {role: _password_for(role) for (_label, _phone, role) in TEST_USERS}
    seeded_roles = [role for role, pw in passwords.items() if pw]
    if not seeded_roles:
        # Fail CLOSED. Seeding is explicitly enabled but no password was supplied,
        # so there is no safe way to proceed: inventing one creates accounts nobody
        # can use, and any built-in default would be a committed credential again —
        # exactly what removing the literals was meant to end.
        logger.error(
            "  [test_users] SEED_TEST_USERS is enabled but no password was found — "
            "skipping seeding. Set %s for a shared password, or %s_<ROLE> per role "
            "(Azure app settings or your local .env).",
            SEED_PASSWORD_ENV,
            SEED_PASSWORD_ENV,
        )
        return

    skipped = [role for role, pw in passwords.items() if not pw]
    if skipped:
        logger.info(
            "  [test_users] No password supplied for %s — those roles are not seeded.",
            "/".join(sorted(skipped)),
        )

    db = SessionLocal()
    try:
        clinic = _get_or_create_default_clinic(db)

        # 1) Upsert the selected users first so cross-role FKs are available.
        users = {}
        for label, phone, role in TEST_USERS:
            if passwords[role]:
                users[role] = _upsert_user(db, label, phone, passwords[role], role)

        # 2) Relational graph, role by role. Each step is skipped when the roles
        #    it joins were not seeded, so a partial selection still commits a
        #    consistent graph rather than failing on a missing key.
        if "doctor" in users:
            _ensure_doctor_profile(db, users["doctor"].id)
            _ensure_membership(db, users["doctor"].id, clinic.id, primary=True)
        if "clinic_admin" in users:
            _ensure_membership(db, users["clinic_admin"].id, clinic.id, primary=False)

        patient = (
            _ensure_patient(db, users["patient"].id, clinic.id) if "patient" in users else None
        )

        # Everything below hangs off the test patient; without it there is no
        # subject to assign, observe or visit.
        if patient is not None:
            if "doctor" in users:
                _ensure_doctor_patient(db, users["doctor"].id, patient.id, clinic.id)
            if "caregiver" in users:
                _ensure_caregiver_link(db, users["caregiver"].id, patient.id, "Test Caregiver")
            if "nurse" in users:
                _ensure_nurse_visit(db, users["nurse"].id, patient.id, "Test Patient")
            if "gp" in users and "nurse" in users:
                _ensure_gp_territorial_access(
                    db,
                    gp_user_id=users["gp"].id,
                    nurse_user_id=users["nurse"].id,
                    patient_id=patient.id,
                )

        db.commit()
        logger.info(
            "  [test_users] Ensured %d test accounts + relational graph (%s).",
            len(users),
            "/".join(sorted(users)),
        )
    except Exception as e:  # never break the deploy (start.sh treats it as fatal)
        db.rollback()
        logger.error("  [test_users] Seed failed (non-fatal): %s", e)
    finally:
        db.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    seed()
