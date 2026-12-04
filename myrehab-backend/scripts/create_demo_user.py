#!/usr/bin/env python3
"""Create a demo DOCTOR account for local development (bypasses OTP/SMS).

Usage (from backend/ dir, venv active, DATABASE_URL set):
    python scripts/create_demo_user.py

Optional env overrides:
    DEMO_PHONE     (default +998901112233)
    DEMO_PASSWORD  (default demo12345)
    DEMO_NAME      (default Demo Doctor)
    DEMO_ROLE      (default doctor; also: admin)

Login auto-provisions the doctor's clinic membership on first sign-in.
"""
from __future__ import annotations

import os
import sys

# Ensure backend/ is importable (so `import app...` works when run directly)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy.orm import sessionmaker

from _shared import get_engine, setup_environment
from app.core.encryption import hash_field
from app.core.security import get_password_hash
from app.models.clinic import Clinic
from app.models.user import User


def _normalize_uz_phone(raw_phone: str) -> str:
    digits = "".join(ch for ch in raw_phone if ch.isdigit())
    if len(digits) == 9:
        digits = "998" + digits
    if len(digits) != 12 or not digits.startswith("998"):
        raise ValueError("DEMO_PHONE must be Uzbek format (+998XXXXXXXXX)")
    return "+" + digits


def main() -> None:
    setup_environment()

    phone = _normalize_uz_phone(os.environ.get("DEMO_PHONE") or "+998901112233")
    password = os.environ.get("DEMO_PASSWORD") or "demo12345"
    name = os.environ.get("DEMO_NAME") or "Demo Doctor"
    role = (os.environ.get("DEMO_ROLE") or "doctor").strip().lower()

    engine = get_engine()
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = SessionLocal()
    try:
        clinic = db.query(Clinic).filter(Clinic.slug == "default").first()
        if not clinic:
            raise SystemExit(
                "ERROR: default clinic not found. Run migrations (alembic upgrade head) first."
            )

        user = db.query(User).filter(User.phone_hash == hash_field(phone)).first()
        if user:
            user.full_name = name
            user.role = role
            user.hashed_password = get_password_hash(password)
            user.is_active = True
            user.phone_verified = True
            action = "updated"
        else:
            user = User(
                phone=phone,
                full_name=name,
                role=role,
                hashed_password=get_password_hash(password),
                is_active=True,
                phone_verified=True,
            )
            db.add(user)
            action = "created"

        db.commit()
        db.refresh(user)

        print("=" * 56)
        print(f"  Demo account {action} (id={user.id}, role={user.role})")
        print("  ---------------------------------------------------")
        print(f"  Phone (login) : {phone}")
        print(f"  Password      : {password}")
        print("=" * 56)
    finally:
        db.close()


if __name__ == "__main__":
    main()
