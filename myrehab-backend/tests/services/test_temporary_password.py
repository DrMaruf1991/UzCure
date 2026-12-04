from datetime import datetime, timedelta, timezone

from app.core.security import verify_password
from app.models.user import User
from app.services.temporary_password import (
    generate_temporary_password,
    issue_temporary_password,
    temporary_password_expired,
)


def test_generated_passwords_are_long_and_unique():
    passwords = {generate_temporary_password() for _ in range(500)}
    assert len(passwords) == 500
    assert all(len(p.replace("-", "")) >= 12 for p in passwords)


def test_issue_stores_only_a_hash_and_a_72_hour_expiry():
    user = User(role="doctor", hashed_password="!PENDING_REGISTRATION")
    now = datetime(2026, 9, 11, 10, 0, tzinfo=timezone.utc)

    password, expires_at = issue_temporary_password(user, now=now)

    assert password not in user.hashed_password
    assert verify_password(password, user.hashed_password)
    assert user.must_change_password is True
    assert expires_at == now + timedelta(hours=72)


def test_expiry_is_only_reported_for_a_pending_change():
    now = datetime(2026, 9, 11, tzinfo=timezone.utc)
    user = User(role="doctor", must_change_password=True, temp_password_expires_at=now - timedelta(seconds=1))
    assert temporary_password_expired(user, now=now) is True
    user.must_change_password = False
    assert temporary_password_expired(user, now=now) is False
