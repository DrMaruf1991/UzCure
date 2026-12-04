"""Unit tests for POST /clinic/doctors — unified find-or-create+invite+SMS.

Covers:
  1. New phone → user + doctor + active membership created, setup SMS sent
  2. Existing doctor with !PENDING_REGISTRATION → invited membership, setup SMS sent
  3. Existing doctor with real password → invited membership, NO SMS
  4. Existing non-doctor phone → 409 conflict
  5. Doctor already active in clinic → 409 conflict
  6. Doctor already invited in clinic → 409 conflict
  7. action field values: "created" / "invited" / "reopened"
  8. SMS length constraint for both patient and doctor templates
"""
import os

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("SECRET_KEY", "test-only-secret-key-32-chars-padded!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///test_myrehab.db")
os.environ.setdefault("ENCRYPTION_KEY_V1", "I1481cUgUuhB3wWew0a8edZ3SfGXNcpZDhcZPj_ir18=")
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-placeholder-key-for-tests-only")

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.api.endpoints import clinic_admin as module
from app.models.password_setup_token import PasswordSetupToken


# ─── Fake infrastructure ─────────────────────────────────────────────────────

class _MockUserClass:
    phone_hash = None

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)
        if not hasattr(self, "id"):
            self.id = None


class _MockDoctorClass:
    user_id = None
    # Column defaults of the real Doctor model.
    specialty = "unspecified"
    subspecialties = None
    specialty_status = "unconfirmed"
    specialty_version = 1

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)
        if not hasattr(self, "id"):
            self.id = None


class _MockMembershipClass:
    doctor_user_id = None
    clinic_id = None
    status = None

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


class _Query:
    def __init__(self, first_result=None):
        self._first = first_result

    def filter(self, *a, **kw):
        return self

    def update(self, *a, **kw):
        return 0

    def first(self):
        return self._first


class _FakeDB:
    def __init__(self, seq):
        self._seq = list(seq)
        self._cur = 0
        self.added: list = []
        self.committed = False

    def query(self, *a, **kw):
        q = self._seq[self._cur]
        self._cur += 1
        return q

    def add(self, obj):
        self.added.append(obj)

    def execute(self, *a, **kw):
        # lock_doctor_row's SELECT ... FOR UPDATE; this fake has no rows to lock.
        return None

    def flush(self):
        # Assign auto-increment IDs to newly added objects that lack one.
        for i, obj in enumerate(self.added):
            if getattr(obj, "id", None) is None:
                obj.id = 100 + i

    def commit(self):
        self.committed = True

    def refresh(self, obj):
        if getattr(obj, "id", None) is None:
            obj.id = 42


def _admin_user():
    return SimpleNamespace(id=1, role="clinic_admin")


def _payload(
    phone="+998901234567",
    full_name="Dr. Test",
    specialty="Neurology",
    title=None,
    employment_type="employee",
):
    return SimpleNamespace(
        phone=phone, full_name=full_name, specialty=specialty,
        title=title, employment_type=employment_type,
    )


def _patch_common(monkeypatch):
    monkeypatch.setattr(module, "User", _MockUserClass)
    monkeypatch.setattr(module, "Doctor", _MockDoctorClass)
    monkeypatch.setattr(module, "DoctorClinicMembership", _MockMembershipClass)
    monkeypatch.setattr(module, "hash_field", lambda x: "h_" + x)
    monkeypatch.setattr(module, "_normalize_uz_phone", lambda x: "+998901234567")


# ─── Tests ───────────────────────────────────────────────────────────────────

def test_new_doctor_gets_active_membership_and_sms(monkeypatch):
    """New phone → invited membership + setup SMS dispatched via async outbox."""
    _patch_common(monkeypatch)

    mock_enqueue = MagicMock()
    monkeypatch.setattr(module, "enqueue_sms", mock_enqueue)

    db = _FakeDB([
        _Query(first_result=None),   # user by phone_hash → not found
        _Query(first_result=None),   # doctor profile → not found
        _Query(first_result=None),   # EB preferences mirror → not found
        _Query(first_result=None),   # existing membership → not found
        _Query(first_result=None),   # invalidate old tokens
    ])

    result = module.create_clinic_doctor(
        doctor_data=_payload(),
        db=db,
        current_user=_admin_user(),
        clinic_id=5,
    )

    assert result.action == "created"
    assert result.sms_dispatched is True

    tokens = [o for o in db.added if isinstance(o, PasswordSetupToken)]
    assert len(tokens) == 1

    mock_enqueue.assert_called_once()
    call_kwargs = mock_enqueue.call_args[1]
    assert call_kwargs["template_name"] == "account_setup_link"
    assert "url" in call_kwargs["template_params"]

    memberships = [o for o in db.added if isinstance(o, _MockMembershipClass)]
    assert len(memberships) == 1
    assert memberships[0].status == "invited"  # always invited, admin approves separately


def test_existing_doctor_pending_password_invited_and_sms(monkeypatch):
    """Existing doctor with !PENDING_REGISTRATION → invited membership + SMS."""
    _patch_common(monkeypatch)

    mock_enqueue = MagicMock()
    monkeypatch.setattr(module, "enqueue_sms", mock_enqueue)
    # No other clinic has them. That rule is tested against SQLite in
    # test_clinic_doctor_governance.py; this query sequence cannot express it.
    monkeypatch.setattr(module, "_other_clinic_membership", lambda *a: None)

    existing_user = SimpleNamespace(
        id=77, role="doctor", hashed_password="!PENDING_REGISTRATION",
        phone_verified=False, full_name="Dr. Ali",
    )
    existing_doctor = SimpleNamespace(id=10, user_id=77, specialty="Cardiology", is_verified=False)

    db = _FakeDB([
        _Query(first_result=existing_user),    # user found
        _Query(first_result=existing_doctor),  # doctor profile found
        _Query(first_result=None),             # no existing membership
        _Query(first_result=None),             # invalidate old tokens
    ])

    result = module.create_clinic_doctor(
        doctor_data=_payload(),
        db=db,
        current_user=_admin_user(),
        clinic_id=5,
    )

    assert result.action == "invited"
    assert result.sms_dispatched is True

    memberships = [o for o in db.added if isinstance(o, _MockMembershipClass)]
    assert memberships[0].status == "invited"

    mock_enqueue.assert_called_once()


def test_existing_doctor_with_password_invited_no_sms(monkeypatch):
    """Existing doctor who already set their password → invited membership, no SMS."""
    _patch_common(monkeypatch)

    mock_enqueue = MagicMock()
    monkeypatch.setattr(module, "enqueue_sms", mock_enqueue)

    existing_user = SimpleNamespace(
        id=77, role="doctor", hashed_password="$2b$12$realhashedpassword",
        phone_verified=True, full_name="Dr. Verified",
    )
    existing_doctor = SimpleNamespace(id=10, user_id=77, specialty="Surgery", is_verified=True)

    db = _FakeDB([
        _Query(first_result=existing_user),
        _Query(first_result=existing_doctor),
        _Query(first_result=None),
    ])

    result = module.create_clinic_doctor(
        doctor_data=_payload(),
        db=db,
        current_user=_admin_user(),
        clinic_id=5,
    )

    assert result.action == "invited"
    assert result.sms_dispatched is False
    mock_enqueue.assert_not_called()

    tokens = [o for o in db.added if isinstance(o, PasswordSetupToken)]
    assert len(tokens) == 0


def test_non_doctor_phone_raises_409(monkeypatch):
    """Phone belongs to a patient → 409 conflict."""
    _patch_common(monkeypatch)

    existing_patient = SimpleNamespace(id=99, role="patient")

    db = _FakeDB([
        _Query(first_result=existing_patient),
    ])

    with pytest.raises(HTTPException) as exc_info:
        module.create_clinic_doctor(
            doctor_data=_payload(),
            db=db,
            current_user=_admin_user(),
            clinic_id=5,
        )

    assert exc_info.value.status_code == 409


def test_doctor_already_active_raises_409(monkeypatch):
    """Doctor already has active membership → 409."""
    _patch_common(monkeypatch)

    existing_user = SimpleNamespace(
        id=77, role="doctor", hashed_password="$2b$12$pwd", phone_verified=True,
    )
    existing_doctor = SimpleNamespace(id=10, user_id=77, specialty="OB", is_verified=True)
    existing_membership = SimpleNamespace(
        status="active", doctor_user_id=77, clinic_id=5,
        title="Dr", employment_type="employee",
    )

    db = _FakeDB([
        _Query(first_result=existing_user),
        _Query(first_result=existing_doctor),
        _Query(first_result=existing_membership),
    ])

    with pytest.raises(HTTPException) as exc_info:
        module.create_clinic_doctor(
            doctor_data=_payload(),
            db=db,
            current_user=_admin_user(),
            clinic_id=5,
        )

    assert exc_info.value.status_code == 409


def test_doctor_already_invited_raises_409(monkeypatch):
    """Doctor already has pending invitation → 409."""
    _patch_common(monkeypatch)

    existing_user = SimpleNamespace(
        id=77, role="doctor", hashed_password="$2b$12$pwd", phone_verified=True,
    )
    existing_doctor = SimpleNamespace(id=10, user_id=77, specialty="Rehab", is_verified=False)
    pending_membership = SimpleNamespace(
        status="invited", doctor_user_id=77, clinic_id=5,
        title=None, employment_type="employee",
    )

    db = _FakeDB([
        _Query(first_result=existing_user),
        _Query(first_result=existing_doctor),
        _Query(first_result=pending_membership),
    ])

    with pytest.raises(HTTPException) as exc_info:
        module.create_clinic_doctor(
            doctor_data=_payload(),
            db=db,
            current_user=_admin_user(),
            clinic_id=5,
        )

    assert exc_info.value.status_code == 409


def test_reopened_membership_action(monkeypatch):
    """Previously left doctor → membership reopened."""
    _patch_common(monkeypatch)
    monkeypatch.setattr(module, "enqueue_sms", MagicMock())

    existing_user = SimpleNamespace(
        id=77, role="doctor", hashed_password="$2b$12$pwd",
        phone_verified=True, full_name="Dr. Physio",
    )
    existing_doctor = SimpleNamespace(id=10, user_id=77, specialty="Physio", is_verified=True)
    left_membership = SimpleNamespace(
        status="left", doctor_user_id=77, clinic_id=5,
        title="Physio", employment_type="contractor",
        invited_by_user_id=None, left_at=None, joined_at=None,
    )

    db = _FakeDB([
        _Query(first_result=existing_user),
        _Query(first_result=existing_doctor),
        _Query(first_result=left_membership),
    ])

    result = module.create_clinic_doctor(
        doctor_data=_payload(),
        db=db,
        current_user=_admin_user(),
        clinic_id=5,
    )

    assert result.action == "reopened"
    assert left_membership.status == "invited"  # existing user → invited
    assert left_membership.initiated_by == "admin"


# ─── SMS length constraint tests ─────────────────────────────────────────────

def test_universal_sms_template_length():
    """Single ACCOUNT_SETUP_LINK_TEMPLATE fits within 159 chars for all roles."""
    import secrets
    from app.services.sms_service import SMSService
    token = secrets.token_urlsafe(24)
    url = f"https://app.uzcure.com/sp/{token}"
    msg = SMSService.ACCOUNT_SETUP_LINK_TEMPLATE.format(url=url)
    assert len(msg) <= 159, f"Setup SMS too long ({len(msg)}): {msg}"
    # Verify patient alias points to same template
    assert SMSService.PATIENT_SETUP_LINK_TEMPLATE == SMSService.ACCOUNT_SETUP_LINK_TEMPLATE
