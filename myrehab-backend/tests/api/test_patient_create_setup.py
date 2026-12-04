"""Unit tests for POST /patients — password-setup SMS dispatch logic.

Tests cover:
  - New user → PasswordSetupToken created, SMS job enqueued via async outbox
  - Existing user with !PENDING_REGISTRATION password → token created, SMS enqueued
  - Existing user with real hashed password → no token, no SMS
  - Doctor assigned, clinic enrollment created for both cases above
  - sms_dispatched field present in all responses
"""
import os

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("SECRET_KEY", "test-only-secret-key-32-chars-padded!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///test_myrehab.db")
os.environ.setdefault("ENCRYPTION_KEY_V1", "I1481cUgUuhB3wWew0a8edZ3SfGXNcpZDhcZPj_ir18=")
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-test-placeholder-key-for-tests-only")

from types import SimpleNamespace
import contextlib
from unittest.mock import MagicMock


from app.api.endpoints import patients as patients_module
from app.models.password_setup_token import PasswordSetupToken


# ─── Fake infrastructure ──────────────────────────────────────────────────────

class _MockUserClass:
    """Drop-in replacement for the real User class in filter expressions.

    The SQLAlchemy filter `User.phone_hash == x` only needs `phone_hash` to be
    a class attribute (any value).  The FakeDB ignores all .filter() calls.
    """
    phone_hash = None  # satisfies `User.phone_hash == hash_field(...)` lookup

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)
        if not hasattr(self, "id"):
            self.id = None


class _MockPatientClass:
    # Class-level sentinels for SQLAlchemy filter expressions
    user_id = None
    clinic_id = None
    enrollment_status = None

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)
        if not hasattr(self, "id"):
            self.id = None


class _MockDoctorPatientClass:
    # Class-level sentinels for SQLAlchemy filter expressions
    doctor_id = None
    patient_id = None
    clinic_id = None
    status = None
    episode_ended_at = None

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


class _Query:
    """Chainable fake query, ignores all filter/join/order calls."""

    def __init__(self, first_result=None):
        self._first = first_result

    def filter(self, *a, **kw):
        return self

    def update(self, *a, **kw):
        return 0

    def first(self):
        return self._first


class _FakeDB:
    def __init__(self, query_seq):
        self._seq = list(query_seq)
        self._cursor = 0
        self.added: list = []
        self.committed = False

    def query(self, *a, **kw):
        q = self._seq[self._cursor]
        self._cursor += 1
        return q

    def add(self, obj):
        self.added.append(obj)

    def begin_nested(self):
        # The enrollment insert runs in a savepoint (uq_patients_user_clinic).
        return contextlib.nullcontext()

    def flush(self):
        for i, obj in enumerate(self.added):
            if getattr(obj, "id", None) is None:
                obj.id = 100 + i

    def commit(self):
        self.committed = True

    def refresh(self, obj):
        if getattr(obj, "id", None) is None:
            obj.id = 999


def _doctor_user(user_id: int = 10):
    return SimpleNamespace(id=user_id, role="doctor", full_name="Dr. Test")


def _payload(phone: str = "+998901234567", full_name: str = "Ali Valiyev", diagnosis="LBP"):
    return SimpleNamespace(phone=phone, full_name=full_name, diagnosis=diagnosis)


# ─── Tests ───────────────────────────────────────────────────────────────────

def test_new_user_gets_setup_sms(monkeypatch):
    """New user → PasswordSetupToken added, SMS job enqueued via async outbox."""
    monkeypatch.setattr(patients_module, "User", _MockUserClass)
    monkeypatch.setattr(patients_module, "Patient", _MockPatientClass)
    monkeypatch.setattr(patients_module, "DoctorPatient", _MockDoctorPatientClass)
    monkeypatch.setattr(patients_module, "hash_field", lambda x: "h_" + x)
    monkeypatch.setattr(patients_module, "get_active_doctor_membership",
                        lambda db, doc_id, cid: SimpleNamespace())

    mock_enqueue = MagicMock()
    monkeypatch.setattr(patients_module, "enqueue_sms", mock_enqueue)

    db = _FakeDB([
        _Query(first_result=None),   # user by phone_hash → not found
        _Query(first_result=None),   # patient by user_id+clinic → not found
        _Query(first_result=None),   # existing doctor assignment → not found
        _Query(first_result=None),   # invalidate old setup tokens (UPDATE)
    ])

    result = patients_module.create_patient(
        payload=_payload(),
        current_user=_doctor_user(),
        db=db,
        clinic_id=1,
    )

    assert result["created_new_user"] is True
    assert result["sms_dispatched"] is True

    # A PasswordSetupToken was added to the DB session
    setup_tokens = [obj for obj in db.added if isinstance(obj, PasswordSetupToken)]
    assert len(setup_tokens) == 1

    # enqueue_sms called with the correct template
    mock_enqueue.assert_called_once()
    call_kwargs = mock_enqueue.call_args[1]
    assert call_kwargs["template_name"] == "account_setup_link"
    assert "url" in call_kwargs["template_params"]
    assert setup_tokens[0].token in call_kwargs["template_params"]["url"]


def test_existing_user_pending_password_gets_sms(monkeypatch):
    """Existing user still in !PENDING_REGISTRATION state → setup SMS sent."""
    existing_user = SimpleNamespace(
        id=55, role="patient",
        hashed_password="!PENDING_REGISTRATION",
        phone_verified=False,
        full_name="Ali Valiyev",
        phone="+998901234567",
    )
    existing_patient = SimpleNamespace(
        id=77, user_id=55, clinic_id=1,
        enrollment_status="discharged",  # an active one is refused (S5)
        diagnosis="LBP",
    )

    monkeypatch.setattr(patients_module, "User", _MockUserClass)
    monkeypatch.setattr(patients_module, "DoctorPatient", _MockDoctorPatientClass)
    monkeypatch.setattr(patients_module, "hash_field", lambda x: "h_" + x)
    monkeypatch.setattr(patients_module, "get_active_doctor_membership",
                        lambda db, doc_id, cid: SimpleNamespace())

    mock_enqueue = MagicMock()
    monkeypatch.setattr(patients_module, "enqueue_sms", mock_enqueue)

    db = _FakeDB([
        _Query(first_result=existing_user),   # user found
        _Query(first_result=existing_patient),  # patient found
        _Query(first_result=None),              # no existing assignment
        _Query(first_result=None),              # invalidate old tokens (UPDATE)
    ])

    result = patients_module.create_patient(
        payload=_payload(),
        current_user=_doctor_user(),
        db=db,
        clinic_id=1,
    )

    assert result["created_new_user"] is False
    assert result["sms_dispatched"] is True
    mock_enqueue.assert_called_once()
    assert mock_enqueue.call_args[1]["template_name"] == "account_setup_link"


def test_existing_user_with_real_password_no_sms(monkeypatch):
    """Existing user with real bcrypt password → no setup SMS dispatched."""
    existing_user = SimpleNamespace(
        id=55, role="patient",
        hashed_password="$2b$12$realhashedpwd_already_set",
        phone_verified=True,
        full_name="Ali Valiyev",
        phone="+998901234567",
    )
    existing_patient = SimpleNamespace(
        id=77, user_id=55, clinic_id=1,
        enrollment_status="discharged",  # an active one is refused (S5)
        diagnosis="LBP",
    )

    monkeypatch.setattr(patients_module, "User", _MockUserClass)
    monkeypatch.setattr(patients_module, "DoctorPatient", _MockDoctorPatientClass)
    monkeypatch.setattr(patients_module, "hash_field", lambda x: "h_" + x)
    monkeypatch.setattr(patients_module, "get_active_doctor_membership",
                        lambda db, doc_id, cid: SimpleNamespace())

    mock_enqueue = MagicMock()
    monkeypatch.setattr(patients_module, "enqueue_sms", mock_enqueue)

    db = _FakeDB([
        _Query(first_result=existing_user),
        _Query(first_result=existing_patient),
        _Query(first_result=None),   # no existing assignment
    ])

    result = patients_module.create_patient(
        payload=_payload(),
        current_user=_doctor_user(),
        db=db,
        clinic_id=1,
    )

    assert result["sms_dispatched"] is False
    mock_enqueue.assert_not_called()

    # No PasswordSetupToken was added
    setup_tokens = [obj for obj in db.added if isinstance(obj, PasswordSetupToken)]
    assert len(setup_tokens) == 0


def test_response_always_has_sms_dispatched_field(monkeypatch):
    """sms_dispatched is present in the response regardless of user state."""
    monkeypatch.setattr(patients_module, "User", _MockUserClass)
    monkeypatch.setattr(patients_module, "Patient", _MockPatientClass)
    monkeypatch.setattr(patients_module, "DoctorPatient", _MockDoctorPatientClass)
    monkeypatch.setattr(patients_module, "hash_field", lambda x: "h_" + x)
    monkeypatch.setattr(patients_module, "get_active_doctor_membership",
                        lambda db, doc_id, cid: SimpleNamespace())
    monkeypatch.setattr(patients_module, "enqueue_sms", MagicMock())

    db = _FakeDB([
        _Query(first_result=None),
        _Query(first_result=None),
        _Query(first_result=None),
        _Query(first_result=None),
    ])

    result = patients_module.create_patient(
        payload=_payload(),
        current_user=_doctor_user(),
        db=db,
        clinic_id=1,
    )

    assert "sms_dispatched" in result
    assert isinstance(result["sms_dispatched"], bool)
    assert "patient_id" in result
    assert "created_new_user" in result
    assert "created_new_enrollment" in result


def test_new_patient_without_phone_creates_chart_without_sms(monkeypatch):
    """A missing contact number must not force clinicians to invent PHI."""
    monkeypatch.setattr(patients_module, "User", _MockUserClass)
    monkeypatch.setattr(patients_module, "Patient", _MockPatientClass)
    monkeypatch.setattr(patients_module, "DoctorPatient", _MockDoctorPatientClass)
    monkeypatch.setattr(
        patients_module,
        "get_active_doctor_membership",
        lambda db, doc_id, cid: SimpleNamespace(),
    )
    mock_enqueue = MagicMock()
    monkeypatch.setattr(patients_module, "enqueue_sms", mock_enqueue)

    # No phone means there is no user-by-phone lookup and no setup-token query.
    db = _FakeDB([
        _Query(first_result=None),  # patient by new user + clinic
        _Query(first_result=None),  # existing doctor assignment
    ])

    result = patients_module.create_patient(
        payload=_payload(phone=None),
        current_user=_doctor_user(),
        db=db,
        clinic_id=1,
    )

    created_users = [obj for obj in db.added if isinstance(obj, _MockUserClass)]
    assert len(created_users) == 1
    assert created_users[0].phone is None
    assert result["created_new_user"] is True
    assert result["created_new_enrollment"] is True
    assert result["sms_dispatched"] is False
    mock_enqueue.assert_not_called()
    assert not [obj for obj in db.added if isinstance(obj, PasswordSetupToken)]


def test_setup_token_invalidates_previous_unused_tokens(monkeypatch):
    """When issuing a new setup token, old unused tokens are invalidated first."""
    monkeypatch.setattr(patients_module, "User", _MockUserClass)
    monkeypatch.setattr(patients_module, "Patient", _MockPatientClass)
    monkeypatch.setattr(patients_module, "DoctorPatient", _MockDoctorPatientClass)
    monkeypatch.setattr(patients_module, "hash_field", lambda x: "h_" + x)
    monkeypatch.setattr(patients_module, "get_active_doctor_membership",
                        lambda db, doc_id, cid: SimpleNamespace())
    monkeypatch.setattr(patients_module, "enqueue_sms", MagicMock())

    update_called_with: list = []

    class _TrackingQuery(_Query):
        def update(self, values, *a, **kw):
            update_called_with.append(values)
            return 1  # simulate 1 row invalidated

    db = _FakeDB([
        _Query(first_result=None),    # user not found → new
        _Query(first_result=None),    # patient not found → new
        _Query(first_result=None),    # no assignment
        _TrackingQuery(),             # invalidate old tokens
    ])

    patients_module.create_patient(
        payload=_payload(),
        current_user=_doctor_user(),
        db=db,
        clinic_id=1,
    )

    # The UPDATE was called with is_used=True
    assert any("is_used" in str(call) for call in update_called_with)
