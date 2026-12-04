"""Helpers for tests that build clinical fixtures on a real database.

A `Patient` carries NOT NULL foreign keys to `clinics` and `users`. Many tests
construct one with hardcoded ids and never create the rows those ids point at:

    Patient(user_id=9001, clinic_id=1, enrollment_status="active")

On SQLite that works, because SQLite does not enforce foreign keys unless
PRAGMA foreign_keys is on. On Postgres every such insert fails:

    ForeignKeyViolation: Key (clinic_id)=(1) is not present in table "clinics"
    ForeignKeyViolation: Key (user_id)=(9003) is not present in table "users"

That was the single largest cause of failure once the Postgres suite could run
at all, and it is why these tests could never have been run against a real
database despite exercising real database behaviour.

`ensure_referenced_rows` creates exactly the rows the test's own ids refer to —
nothing more. It is deliberately explicit at each call site rather than an
autouse fixture that seeds a tenant behind every test: the clinic ids in use are
not all the same (1, 91 and 92 all appear, and two of them exist precisely so a
test can prove data does not leak between them), so an implicit baseline would
both under-serve those tests and hide what they depend on.

Rows are built through the ORM, not raw SQL: several NOT NULL columns carry
Python-side defaults (clinics.country among them) that a raw INSERT bypasses.
"""

from __future__ import annotations

import secrets
from typing import Optional


def throwaway_password() -> str:
    """A login password that exists only for the life of this test process.

    NOT A LITERAL IN THE SOURCE, deliberately. A credential-shaped constant in a
    test file is indistinguishable -- to a secret scanner, and to a person
    reading a diff -- from a real credential that leaked, so every one of them
    costs somebody the work of deciding which it is. GitGuardian stopped this
    pull request twice over exactly that.

    A test creates its user and logs in as them inside one process, so the value
    never has to be knowable anywhere else. The suffix keeps it acceptable to
    any password policy that might later apply at the login boundary.
    """
    return secrets.token_urlsafe(24) + "aA1!"


def ensure_referenced_rows(
    db,
    *,
    clinic_id: Optional[int] = None,
    user_id: Optional[int] = None,
    role: str = "patient",
):
    """Create the clinic and user a fixture's hardcoded ids point at.

    Idempotent, so a test that already created them — or that runs after another
    test in the same transaction — is unaffected. Returns nothing: the caller
    already knows the ids, because it chose them.
    """
    from app.models.clinic import Clinic
    from app.models.user import User

    if clinic_id is not None and db.get(Clinic, clinic_id) is None:
        db.add(
            Clinic(
                id=clinic_id,
                name=f"Test Clinic {clinic_id}",
                slug=f"test-clinic-{clinic_id}",
            )
        )
        db.flush()

    if user_id is not None and db.get(User, user_id) is None:
        db.add(User(id=user_id, role=role))
        db.flush()


def ensure_patient_row(db, *, patient_id, clinic_id, user_id=None, doctor_id=None):
    """Create the `patients` row a hardcoded patient id points at, and its parents.

    `ensure_referenced_rows` covers the clinic and the user. It does not cover
    the patient itself, and a fixture that writes `RehabPlan(patient_id=90210)`
    needs `patients.id = 90210` to exist for the same reason it needs the
    clinic: on Postgres `rehab_plans_patient_id_fkey` rejects the insert, while
    SQLite accepts it silently.

    The id is set EXPLICITLY rather than letting the sequence assign one,
    because the caller has already written that number into the rows it is
    about to create. `user_id` defaults to `patient_id`: these fixtures pick
    ids in a private high range, so reusing the number is unambiguous and saves
    every call site inventing a second one. Pass `doctor_id` to have that user
    created too, for fixtures whose plans carry a `doctor_id`.

    Idempotent, like `ensure_referenced_rows`.
    """
    from app.models.patient import Patient

    user_id = patient_id if user_id is None else user_id
    ensure_referenced_rows(db, clinic_id=clinic_id, user_id=user_id, role="patient")
    if doctor_id is not None:
        ensure_referenced_rows(db, user_id=doctor_id, role="doctor")

    if db.get(Patient, patient_id) is None:
        db.add(
            Patient(
                id=patient_id,
                user_id=user_id,
                clinic_id=clinic_id,
                enrollment_status="active",
            )
        )
        db.flush()


def ensure_plan_row(db, *, plan_id, patient_id, clinic_id, doctor_id=None, **fields):
    """Create the `rehab_plans` row a hardcoded plan id points at, and its parents.

    The same problem one level up from `ensure_patient_row`: a fixture that
    writes `PlanExercise(plan_id=90510)` or `DailyTask(plan_id=90510)` needs
    `rehab_plans.id = 90510` to exist, and on Postgres the insert is refused
    without it. Creates the clinic, the user, the patient and then the plan.

    `diagnosis` is set because the column is NOT NULL and encrypted; pass
    `**fields` to override anything the test cares about.
    """
    from app.models.rehab_plan import RehabPlan

    ensure_patient_row(db, patient_id=patient_id, clinic_id=clinic_id, doctor_id=doctor_id)
    if db.get(RehabPlan, plan_id) is not None:
        return plan_id

    row = dict(
        id=plan_id,
        patient_id=patient_id,
        clinic_id=clinic_id,
        doctor_id=doctor_id,
        status="active",
        diagnosis="test",
    )
    row.update(fields)
    db.add(RehabPlan(**row))
    db.flush()
    return plan_id


def ensure_plan_exercise(db, *, plan_id, clinic_id=None, name="Test Exercise"):
    """Create a plan exercise a DailyTask can legally point at, and return its id.

    daily_tasks.plan_exercise_id is a NOT NULL foreign key. Tests hardcode ids
    like 1 or 701 and never create the row, which SQLite ignored and Postgres
    rejects. exercise_id is a plain integer column, not a foreign key, so no
    exercise catalogue row is needed -- only the plan_exercises row itself.
    """
    from app.models.plan_exercise import PlanExercise

    # Idempotent per plan: a test may build several DailyTask rows across helper
    # functions, and they should all point at the same plan exercise rather than
    # accumulate one per task.
    existing = (
        db.query(PlanExercise).filter(PlanExercise.plan_id == plan_id).first()
    )
    if existing is not None:
        return existing.id

    pe = PlanExercise(
        plan_id=plan_id,
        clinic_id=clinic_id,
        exercise_name=name,
        # A registry-shaped id: the model validates it is a string of length >= 3
        # and warns (does not raise) if it does not match specialty_category_NNN.
        exercise_id="neuro_brain_ul_reach_sit_001",
    )
    db.add(pe)
    db.flush()
    return pe.id


def issue_session_token(db, *, user_id, role, clinic_id=None, is_verified=True):
    """Mint an access token bound to a REAL session row, as login does.

    app/api/deps/__init__.py:64 reads `payload["sid"]` and denies the request
    when it is missing or names a revoked/absent session — deliberate protection
    for PHI, so a stolen or logged-out token cannot outlive its session:

        "A token carrying a sid whose session is revoked/missing is denied."

    Tests that called `create_access_token(...)` directly produced `sid: None`
    and got 401 "Invalid token". Tests asserting REFUSAL still passed, because an
    invalid token is also refused — so the gap stayed hidden and only the tests
    expecting success revealed it.

    Minting the session here means those tests exercise the real authentication
    path, revocation included, instead of a token shape the application no longer
    accepts.
    """
    from datetime import datetime, timedelta, timezone

    from app.core.security import create_access_token
    from app.models.user_session import UserSession

    now = datetime.now(timezone.utc)
    sess = UserSession(
        user_id=user_id,
        token_hash="",
        device_info="test",
        ip_address="127.0.0.1",
        is_active=True,
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(days=30),
        revoked_at=None,
    )
    db.add(sess)
    db.flush()

    return create_access_token(
        subject=str(user_id),
        role=role,
        is_verified=is_verified,
        current_clinic_id=clinic_id,
        sid=str(sess.id),
    )


# ---------------------------------------------------------------------------
# Assert on CODE, not on the comments that explain it.
#
# Three separate tests in this suite were fooled by their own explanatory
# comment: a comment recording a defect necessarily QUOTES the old expression,
# so a naive `"old_expr" in source` matches the explanation and reports a fixed
# bug as still present.
#
# Prefer a behavioural assertion. Where a source assertion is genuinely the
# right tool -- proving a dangerous CONSTRUCT is absent, which no runtime test
# can show -- strip the prose first.
# ---------------------------------------------------------------------------
import inspect as _inspect
import re as _re

_TRIPLE_D = chr(34) * 3
_TRIPLE_S = chr(39) * 3


def code_only(obj_or_text) -> str:
    """Source with comments and docstrings removed.

    Accepts a module, class, function, or raw source text.
    """
    text = (
        obj_or_text
        if isinstance(obj_or_text, str)
        else _inspect.getsource(obj_or_text)
    )
    lines = []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        lines.append(_re.sub(r"\s+#.*$", "", line))
    body = "\n".join(lines)
    for quote in (_TRIPLE_D, _TRIPLE_S):
        pattern = _re.escape(quote) + r"[\s\S]*?" + _re.escape(quote)
        body = _re.sub(pattern, "", body)
    return body
